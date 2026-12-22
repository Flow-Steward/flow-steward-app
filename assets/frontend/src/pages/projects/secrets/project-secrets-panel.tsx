import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DsAlert } from "@/components/shared/design-system-primitives";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useProjectAllows } from "@/lib/auth/project-permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime } from "@/lib/time/user-timezone";
import {
  createProjectSecret,
  deleteProjectSecret,
  fetchProjectSecrets,
  type ProjectSecret,
  projectSecretsQueryKey,
  replaceProjectSecretValue,
} from "@/pages/projects/secrets/api";
import { ReplaceSecretValueDialog, SecretEditorDialog } from "@/pages/registry/secrets/secret-dialogs";
import { EMPTY_SECRET_EDITOR, type SecretEditorState } from "@/pages/registry/secrets/secret-form-model";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "";
}

/**
 * The project's own stored secrets (ADR 0076 §8c). `secrets.read` lists their names
 * and use; `secrets.project.manage` in this project, which a role of a place may
 * hold, also creates one, replaces its value and deletes one nothing uses. A value is
 * write-only: it is never received or shown.
 */
export function ProjectSecretsPanel({ projectId }: Readonly<{ projectId: string }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const canRead = useProjectAllows(projectId, "secrets.read");
  const canManage = useProjectAllows(projectId, "secrets.project.manage");
  const [creating, setCreating] = useState(false);
  const [editor, setEditor] = useState<SecretEditorState>(EMPTY_SECRET_EDITOR);
  const [editorError, setEditorError] = useState("");
  const [replacing, setReplacing] = useState<ProjectSecret | null>(null);
  const [deleting, setDeleting] = useState<ProjectSecret | null>(null);
  const [feedback, setFeedback] = useState("");
  const secrets = useQuery({
    queryKey: projectSecretsQueryKey(projectId),
    queryFn: () => fetchProjectSecrets(projectId),
    enabled: Boolean(projectId) && canRead,
    retry: false,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["secrets"] });
  const create = useMutation({
    mutationFn: () => createProjectSecret(projectId, { name: editor.name.trim(), description: editor.description, value: editor.value }),
    onSuccess: async (created) => {
      setCreating(false);
      setFeedback(t("react.registry.secrets.created_message", "Secret {value0} created.", { value0: created.name || editor.name.trim() }));
      await refresh();
    },
    onError: (error) => setEditorError(errorText(error)),
  });
  const replace = useMutation({
    mutationFn: (value: string) => replaceProjectSecretValue(projectId, replacing?.id ?? "", value),
    onSuccess: async () => {
      setFeedback(t("react.registry.secrets.value_replaced", "The value of {value0} was replaced.", { value0: replacing?.name ?? "" }));
      setReplacing(null);
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (secret: ProjectSecret) => deleteProjectSecret(projectId, secret.id),
    onSuccess: async (_result, secret) => {
      setFeedback(t("react.registry.secrets.deleted", "Secret {value0} deleted.", { value0: secret.name }));
      await refresh();
    },
  });
  if (!canRead) return null;
  const submit = () => {
    let problem = "";
    if (!editor.name.trim()) problem = t("react.registry.secrets.name_required", "Enter a name.");
    else if (!editor.value) problem = t("react.registry.secrets.value_required", "Enter the value.");
    setEditorError(problem);
    if (!problem) create.mutate();
  };
  const rows = secrets.data ?? [];
  return (
    <Card className="fs-card" data-testid="project-secrets-panel">
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle className="text-lg">{t("react.projects.secrets.title", "Project secrets")}</CardTitle>
            <CardDescription>
              {t("react.projects.secrets.description", "Secrets that belong to this project. Only their names are shown; a stored value is never shown again.")}
            </CardDescription>
          </div>
          {canManage ? (
            <Button
              data-testid="project-secret-new"
              onClick={() => {
                setEditor(EMPTY_SECRET_EDITOR);
                setEditorError("");
                create.reset();
                setCreating(true);
              }}
              size="sm"
              type="button"
              variant="primary"
            >
              <Plus className="h-3.5 w-3.5" />
              {t("react.registry.secrets.create_title", "New secret")}
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {feedback ? <DsAlert tone="success" title={t("react.registry.secrets.done", "Done")}>{feedback}</DsAlert> : null}
        {secrets.isError ? (
          <DsAlert tone="danger" title={t("react.registry.secrets.load_failed", "Could not load secrets")}>{errorText(secrets.error)}</DsAlert>
        ) : null}
        {remove.isError ? (
          <DsAlert tone="danger" title={t("react.projects.secrets.delete_failed", "Not deleted")}>{errorText(remove.error)}</DsAlert>
        ) : null}
        {secrets.isSuccess && !rows.length ? (
          <p className="fs-empty-copy">{t("react.projects.secrets.empty", "This project has no secrets of its own yet.")}</p>
        ) : null}
        {rows.length ? (
          <div className="fs-table-scroll">
            <table aria-label={t("react.projects.secrets.title", "Project secrets")} className="fs-table fs-management-table">
              <thead>
                <tr>
                  <th>{t("react.registry.secrets.name", "Name")}</th>
                  <th>{t("react.registry.secrets.used_by", "Used by")}</th>
                  <th>{t("react.registry.secrets.value_changed_column", "Value changed")}</th>
                  {canManage ? <th aria-label={t("monitoring.table.actions", "Actions")} /> : null}
                </tr>
              </thead>
              <tbody>
                {rows.map((secret) => {
                  const uses = secret.usage_count ?? 0;
                  return (
                    <tr data-testid={`project-secret-${secret.id}`} key={secret.id}>
                      <td>
                        <span className="fs-ink-primary font-medium">{secret.name}</span>
                        {secret.description ? <span className="block text-xs fs-ink-tertiary">{secret.description}</span> : null}
                      </td>
                      <td>
                        {uses > 0
                          ? t("react.registry.secrets.used_count", "{value0} place(s)", { value0: String(uses) })
                          : <span className="fs-ink-tertiary">{t("react.registry.secrets.unused", "nothing yet")}</span>}
                      </td>
                      <td>{secret.value_updated_at ? formatUserDateTime(secret.value_updated_at) : ""}</td>
                      {canManage ? (
                        <td className="fs-table-action-cell">
                          <span className="fs-footer-actions">
                            <Button
                              onClick={() => {
                                replace.reset();
                                setReplacing(secret);
                              }}
                              size="sm"
                              type="button"
                              variant="ghost"
                            >
                              {t("react.registry.secrets.replace", "Replace value")}
                            </Button>
                            {uses === 0 ? (
                              <Button
                                busy={remove.isPending && remove.variables?.id === secret.id}
                                onClick={() => {
                                  remove.reset();
                                  setDeleting(secret);
                                }}
                                size="sm"
                                type="button"
                                variant="ghost-danger"
                              >
                                {t("react.registry.secrets.delete", "Delete")}
                              </Button>
                            ) : null}
                          </span>
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </CardContent>
      {canManage ? (
        <>
          <SecretEditorDialog
            addDescription={t("react.projects.secrets.add_description", "Store a value for this project. Its workflows may use it; it is never shown again.")}
            editing={null}
            editor={editor}
            error={editorError}
            mode={creating ? "add" : "closed"}
            onClose={() => setCreating(false)}
            onSubmit={submit}
            saving={create.isPending}
            setEditor={setEditor}
          />
          <ReplaceSecretValueDialog
            error={errorText(replace.error)}
            key={replacing?.id ?? "none"}
            onClose={() => setReplacing(null)}
            onSubmit={(value) => replace.mutate(value)}
            saving={replace.isPending}
            secret={replacing}
          />
          <ConfirmDialog
            body={t("react.projects.secrets.delete_body", "The secret and its value are deleted. Nothing uses it.")}
            confirmLabel={t("react.registry.secrets.delete", "Delete")}
            destructive
            onCancel={() => setDeleting(null)}
            onConfirm={() => {
              if (deleting) remove.mutate(deleting);
              setDeleting(null);
            }}
            open={Boolean(deleting)}
            title={t("react.projects.secrets.delete_title", "Delete {value0}?", { value0: deleting?.name ?? "" })}
          />
        </>
      ) : null}
    </Card>
  );
}
