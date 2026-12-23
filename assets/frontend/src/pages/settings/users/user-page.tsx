import { useState, type Dispatch, type SetStateAction } from "react";
import { Link, useParams } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { DsAlert, DsCard, DsPageHeader, PageContainer } from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { Button } from "@/components/ui/button";
import { scopedAdminLabel } from "@/lib/auth/account-role-labels";
import { hasCapability } from "@/lib/auth/capabilities";
import { sessionPermissions } from "@/lib/auth/permissions";
import { useAuth } from "@/lib/auth/useAuth";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { ChoiceGridPanel } from "@/pages/settings/hub/choice-grid-panel";
import { fetchUsersCollection } from "@/pages/settings/shared/api";
import type { UserRecord } from "@/pages/settings/shared/types";
import { useAccountOwner } from "./owner-transfer-api";
import { editorForUser, editorValidationError, persistUserEditor } from "./user-editor-helpers";
import { userLabel, type EditorState } from "./user-form-model";
import { UserControlsFields, UserIdentityFields, UserRoleFieldset } from "./user-dialogs";
import { userAccessSection } from "./user-access-section";

/** The list's own query key prefix: saving here refreshes Users & access too. */
const USERS_QUERY_KEY = ["settings", "users"] as const;

/**
 * The User block: what the Edit user dialog had (name, the read-only e-mail, the role
 * in this company unless a module's access block sets it, and the sign-in controls),
 * saved through the same endpoint with the same checks.
 */
function UserSection({
  adminRoleLabel,
  authUserId,
  editor,
  error,
  onSubmit,
  rolesElsewhere,
  saving,
  setEditor,
  user,
}: Readonly<{
  adminRoleLabel?: string;
  authUserId?: string;
  editor: EditorState;
  error: string;
  onSubmit: (event: React.SubmitEvent<HTMLFormElement>) => void;
  rolesElsewhere: boolean;
  saving: boolean;
  setEditor: Dispatch<SetStateAction<EditorState>>;
  user: UserRecord;
}>) {
  const { t } = useI18n();
  return (
    <DsCard
      footer={
        <Button busy={saving} busyLabel={t("react.settings.saving", "Saving…")} form="user-page-editor" type="submit" variant="primary">
          {t("react.settings.save_user", "Save user")}
        </Button>
      }
      title={t("react.settings.user_section", "User")}
    >
      <form
        aria-label={t("react.settings.edit_user_form", "Edit user form")}
        autoComplete="off"
        className="fs-dialog-form"
        id="user-page-editor"
        name="edit-user"
        noValidate
        onSubmit={onSubmit}
      >
        <UserIdentityFields addingUser={false} editor={editor} setEditor={setEditor} />
        {rolesElsewhere ? null : (
          <UserRoleFieldset adminRoleLabel={adminRoleLabel} editingSelf={user.id === authUserId} editor={editor} setEditor={setEditor} />
        )}
        <UserControlsFields editor={editor} setEditor={setEditor} />
        {error ? (
          <DsAlert title={t("react.settings.user_could_not_be_updated", "User could not be updated")} tone="danger">
            {error}
          </DsAlert>
        ) : null}
      </form>
    </DsCard>
  );
}

/** The editor of one loaded person; mounted again (fresh values) for each answer. */
function UserEditor({
  adminRoleLabel,
  authUserId,
  onSaved,
  rolesElsewhere,
  user,
}: Readonly<{
  adminRoleLabel?: string;
  authUserId?: string;
  onSaved: (message: string) => Promise<void>;
  rolesElsewhere: boolean;
  user: UserRecord;
}>) {
  const { t } = useI18n();
  const [editor, setEditor] = useState<EditorState>(() => editorForUser(user));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  async function save(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const validationError = editorValidationError(editor, "edit", t);
    if (validationError) {
      setError(validationError);
      return;
    }
    setSaving(true);
    setError("");
    try {
      await persistUserEditor("edit", editor, user, t);
      await onSaved(t("react.settings.user_details_saved", "Details of {name} were saved.", { name: editor.displayName.trim() || userLabel(user) }));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : t("react.settings.the_user_update_was_not_saved", "The user update was not saved."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <UserSection
      adminRoleLabel={adminRoleLabel}
      authUserId={authUserId}
      editor={editor}
      error={error}
      onSubmit={(event) => ignoreAsyncResult(save(event))}
      rolesElsewhere={rolesElsewhere}
      saving={saving}
      setEditor={setEditor}
      user={user}
    />
  );
}

/**
 * One person's page, opened from Users & access (ADR 0085, amendment 2026-12-23).
 *
 * Without a module's access block it is "Edit user": what the Edit user dialog had.
 * With one it is "Edit user and access": the same User block without the role, then
 * the module's access block (its grids, embedded). The two blocks save separately,
 * each with its own message.
 */
export function SettingsUserPage() {
  const { t } = useI18n();
  const auth = useAuth();
  const queryClient = useQueryClient();
  const { userId = "" } = useParams();
  const isAdmin = hasCapability(sessionPermissions(auth.session), "manage_users");
  const accountId = auth.session?.user?.account_id ?? "";
  const authUserId = auth.session?.user?.id;
  const adminRoleLabel = scopedAdminLabel(auth.session?.account_admin_labels, accountId, t);
  const accessSection = isAdmin ? userAccessSection(auth.session) : null;
  const ownerQuery = useAccountOwner(isAdmin);
  const [message, setMessage] = useState("");
  const userQuery = useQuery({
    queryKey: [...USERS_QUERY_KEY, "person", accountId, userId],
    queryFn: ({ signal }) =>
      fetchUsersCollection({ search: "", role: "", status: "", page: 1, perPage: 5 }, { userIds: [userId], accountId, signal }),
    enabled: isAdmin && Boolean(userId),
    retry: false,
  });
  const user = userQuery.data?.users.find((candidate) => candidate.id === userId) ?? null;
  const title = accessSection
    ? t("react.settings.edit_user_and_access", "Edit user and access")
    : t("react.settings.edit_user", "Edit user");
  // Nobody but the owner changes the owner's details or access (ADR 0085).
  const ownerId = ownerQuery.data?.owner_user_id || "";
  const protectedOwner = Boolean(user && ownerId && user.id === ownerId && user.id !== authUserId);

  async function saved(text: string) {
    setMessage(text);
    await queryClient.invalidateQueries({ queryKey: USERS_QUERY_KEY });
  }

  let body: React.ReactNode;
  if (!isAdmin) {
    body = <DsAlert title={t("react.settings.administrator_access_required", "Administrator access required")} />;
  } else if (userQuery.isLoading) {
    body = <DsLoader label={t("react.settings.loading_user", "Loading user")} variant="wide-block" />;
  } else if (!user) {
    body = <DsAlert title={t("react.settings.user_not_in_company", "This person is not in this company.")} tone="warning" />;
  } else if (protectedOwner) {
    body = <DsAlert title={t("react.settings.owner_page_protected", "Only the company owner changes their own details and access.")} tone="neutral" />;
  } else {
    body = (
      <>
        {message ? <DsAlert title={message} tone="success" /> : null}
        <UserEditor
          adminRoleLabel={adminRoleLabel}
          authUserId={authUserId}
          // A new answer (after a save) opens the editor again with the saved values.
          key={`${user.id}:${user.display_name}:${String(user.is_active)}:${String(user.must_change_password)}:${user.roles.join(",")}`}
          onSaved={saved}
          rolesElsewhere={Boolean(accessSection)}
          user={user}
        />
        {accessSection ? (
          <div className="fs-page-sections" data-testid="user-access-section">
            <ChoiceGridPanel embedded item={user.id} surface={accessSection.surface} title={title} />
          </div>
        ) : null}
      </>
    );
  }

  return (
    <PageContainer className="fs-page-sections" width="wide">
      <div>
        <Link className="fs-link" to="/settings/users">
          {`← ${t("react.settings.users_access", "Users & access")}`}
        </Link>
      </div>
      <DsPageHeader
        description={user ? [userLabel(user), user.email].filter(Boolean).filter((value, index, all) => all.indexOf(value) === index).join(" · ") : ""}
        title={title}
      />
      {body}
    </PageContainer>
  );
}
