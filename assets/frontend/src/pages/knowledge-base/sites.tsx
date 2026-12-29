import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert, DsBadge, DsCheckbox, DsDialog, DsPageHeader, DsRadio, DsTable, PageContainer, RequiredLabel, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { createSite, deleteSite, fetchBases, fetchSites, type KnowledgeSite } from "@/pages/knowledge-base/api";
import { audienceLabel, errorText } from "@/pages/knowledge-base/labels";
import { AgentCodeBlock } from "@/pages/settings/account/ai-agents-copy";

import "@/pages/knowledge-base/knowledge-base.css";
import "@/pages/settings/account/ai-agents.css";

const FORM_ID = "knowledge-site-form";

/** Make a key: a name and the bases it opens. Afterwards the same dialog shows it once. */
function SiteDialog({ onClose }: Readonly<{ onClose: () => void }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [internal, setInternal] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const query = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(false) });
  const bases = (query.data?.bases ?? []).filter((base) => internal || base.audience === "all_employees");
  // A closed base that was picked for a system is not offered to a website.
  const chosen = bases.filter((base) => picked.includes(base.id)).map((base) => base.id);
  const save = useMutation({
    mutationFn: () => createSite({ name, base_ids: chosen, internal }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["knowledge", "sites"] }),
  });
  const secret = save.data?.secret;
  const ready = Boolean(name.trim()) && chosen.length > 0;
  const example = [
    `curl ${globalThis.location.origin}/api/knowledge-site/search \\`,
    `  -H "Authorization: Bearer $FLOW_STEWARD_KEY" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '{"query": "paint for a wooden fence"}'`,
  ].join("\n");
  return (
    <DsDialog
      busy={save.isPending}
      description={t("react.knowledge.site_form_detail", "With the key a website or a system finds cards by the meaning of a question, similar cards and what is linked to them.")}
      eyebrow={t("react.knowledge.title", "Knowledge Base")}
      footer={
        secret ? (
          <Button onClick={onClose} type="button">{t("react.knowledge.site_done", "Done")}</Button>
        ) : (
          <>
            <Button disabled={save.isPending} onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
            <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} disabled={!ready} form={FORM_ID} type="submit">{t("react.knowledge.site_create", "Create the key")}</Button>
          </>
        )
      }
      onClose={onClose}
      open
      title={secret ? t("react.knowledge.site_ready", "The key is ready") : t("react.knowledge.new_site", "New key")}
    >
      {secret ? (
        <div className="fs-dialog-form">
          <DsAlert title={t("react.knowledge.site_once", "Copy the key now. It is shown only once.")} tone="warning">
            <p>{t("react.knowledge.site_server", "Give it to whoever runs the website or the system. It belongs on the server: in a page every visitor could read it, so requests from a browser are refused.")}</p>
          </DsAlert>
          <AgentCodeBlock label={t("react.knowledge.site_key", "Key")} text={secret} />
          <AgentCodeBlock label={t("react.knowledge.site_example", "Example of a question")} text={example} />
        </div>
      ) : (
        <form
          className="fs-dialog-form"
          id={FORM_ID}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (ready) save.mutate();
          }}
        >
          <label className="fs-field">
            <RequiredLabel>{t("react.knowledge.base_name", "Name")}</RequiredLabel>
            <input className="fs-input" maxLength={100} onChange={(event) => setName(event.target.value)} placeholder={t("react.knowledge.site_name_example", "Online shop")} value={name} />
          </label>
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.site_for", "Who sees the answers")}</legend>
            <div className="fs-field-group-body">
              <DsRadio checked={!internal} name="site-for" onChange={() => setInternal(false)} value="website">{t("react.knowledge.site_for_visitors", "Visitors of a website or an app")}</DsRadio>
              <DsRadio checked={internal} name="site-for" onChange={() => setInternal(true)} value="internal">{t("react.knowledge.site_for_employees", "Only employees, in an internal system such as a CRM")}</DsRadio>
            </div>
          </fieldset>
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.site_bases", "What it opens")}</legend>
            <div className="fs-field-group-body fs-knowledge-rows">
              {bases.map((base) => (
                <DsCheckbox checked={chosen.includes(base.id)} key={base.id} onChange={(on) => setPicked((current) => (on ? [...current, base.id] : current.filter((id) => id !== base.id)))}>
                  {base.audience === "all_employees" ? base.name : `${base.name} · ${audienceLabel(base.audience, t)}`}
                </DsCheckbox>
              ))}
              {query.isSuccess && !bases.length ? <span>{internal ? t("react.knowledge.site_none", "There are no knowledge bases yet.") : t("react.knowledge.site_no_bases", "No knowledge base is open to all employees yet.")}</span> : null}
            </div>
            {internal ? null : <span className="fs-field-helper">{t("react.knowledge.site_bases_helper", "Only knowledge bases that all employees can read are listed.")}</span>}
          </fieldset>
          {internal ? (
            <DsAlert title={t("react.knowledge.site_internal_warning", "The system can read everything in these bases")} tone="warning">
              <p>{t("react.knowledge.site_internal_detail", "Flow Steward does not know which employee asks. The system itself has to decide who sees what.")}</p>
            </DsAlert>
          ) : (
            <DsAlert title={t("react.knowledge.site_warning", "Visitors of the website will see everything in these bases")} tone="warning">
              <p>{t("react.knowledge.site_warning_detail", "That is every published card with all its fields. Keep purchase prices and internal rules in another base.")}</p>
            </DsAlert>
          )}
          {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
        </form>
      )}
    </DsDialog>
  );
}

/** Keys with which the company's websites, apps and systems read chosen bases. */
export function KnowledgeSitesPage() {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [doomed, setDoomed] = useState<KnowledgeSite | null>(null);
  const query = useQuery({ queryKey: ["knowledge", "sites"], queryFn: fetchSites, retry: false });
  const remove = useMutation({
    mutationFn: (site: KnowledgeSite) => deleteSite(site.id),
    onSettled: async () => {
      setDoomed(null);
      await queryClient.invalidateQueries({ queryKey: ["knowledge", "sites"] });
    },
  });
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_bases", "Opening Knowledge Base")} />;
  if (!query.data) return <PageContainer width="wide"><DsAlert title={errorText(query.error, t)} tone="danger" /></PageContainer>;
  const title = t("react.knowledge.sites", "API access");
  const columns: DsTableColumn<KnowledgeSite>[] = [
    {
      key: "name",
      header: t("react.knowledge.base_name", "Name"),
      cell: (site) => (
        <span className="fs-knowledge-badges">
          {site.name}
          {site.active ? null : <DsBadge tone="orange">{t("react.knowledge.site_off", "Off")}</DsBadge>}
        </span>
      ),
    },
    {
      key: "for",
      header: t("react.knowledge.site_for", "Who sees the answers"),
      cell: (site) => (site.internal ? t("react.knowledge.site_employees", "Employees") : t("react.knowledge.site_visitors", "Website visitors")),
    },
    {
      key: "bases",
      header: t("react.knowledge.site_bases", "What it opens"),
      cell: (site) => (
        <span className="fs-knowledge-badges">
          {site.bases.map((base) => (
            <span key={base.id}>{base.name}{base.open ? null : <> <DsBadge tone="orange">{t("react.knowledge.site_base_closed", "Closed to this key")}</DsBadge></>}</span>
          ))}
        </span>
      ),
    },
    { key: "used", header: t("react.knowledge.site_last_used", "Last used"), cell: (site) => (site.last_used_at ? formatUserDateTime(site.last_used_at, timezone) : "—") },
    { key: "created", header: t("react.knowledge.site_created", "Created"), cell: (site) => formatUserDateTime(site.created_at, timezone) },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (site) => <Button disabled={remove.isPending} onClick={() => setDoomed(site)} size="sm" type="button" variant="secondary">{t("react.knowledge.counted_delete", "Delete")}</Button>,
    },
  ];
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={<Button onClick={() => setCreating(true)} type="button"><Plus aria-hidden="true" />{t("react.knowledge.new_site", "New key")}</Button>}
        description={t("react.knowledge.sites_detail", "Your website, app or CRM can search the knowledge bases you choose. A key only reads published cards, and the questions are not stored.")}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        title={title}
      />
      {remove.isError ? <DsAlert title={errorText(remove.error, t)} tone="danger" /> : null}
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        <DsTable
          ariaLabel={title}
          columns={columns}
          rowKey={(site) => site.id}
          rows={query.data.sites}
          state={query.data.sites.length ? null : <div className="fs-table-state"><strong>{t("react.knowledge.no_sites", "No website or system reads your knowledge yet")}</strong></div>}
        />
      </article>
      {creating ? <SiteDialog onClose={() => setCreating(false)} /> : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.counted_delete", "Delete")}
        consequence={t("react.knowledge.site_delete_detail", "Whatever uses the key stops finding cards at once. The knowledge bases stay as they are.")}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        objects={doomed ? [doomed.name] : []}
        onCancel={() => setDoomed(null)}
        onConfirm={() => doomed && remove.mutate(doomed)}
        open={Boolean(doomed)}
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.counted_deleting", "Deleting…")}
        title={t("react.knowledge.site_delete_question", "Delete this key?")}
      />
    </PageContainer>
  );
}
