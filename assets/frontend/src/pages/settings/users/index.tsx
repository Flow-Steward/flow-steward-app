import { roleLabel, scopedAdminLabel } from "@/lib/auth/account-role-labels";
import { DsSearchInput } from "@/components/ui/search-input";
import { useFilterSearchParams } from "@/lib/filters/use-filter-search-params";
import { Link, useLocation, useNavigate } from "react-router";
import {
  normalizeUserRoleChoices,
  normalizeUserRoleSummaries,
  userAccessExtension,
  userDirectoryViews,
  type UserDirectoryView,
  type UserRoleSummary,
} from "@/lib/auth/module-settings-metadata";
import { normalizeAccountMemberships } from "@/components/layout/app-shell-helpers";
import { fetchJson } from "@/lib/http/client";
import { directoryFocusUserId, fetchUserDirectoryView } from "./directory-views";
import {
  ROLE_OPTIONS,
  isUserAuthenticatorAction,
  userAuthenticatorActionLabel,
  userLabel,
  type ConfirmAction,
  type ConfirmActionKind,
  type EditorState,
} from "./user-form-model";
import { UserEditorDialog, TemporaryPasswordDialog, ConfirmUserActionDialog } from "./user-dialogs";
import { AddExistingPersonDialog } from "./add-existing-person-dialog";
import { PendingInvitations } from "./pending-invitations";
import { OwnerTransferNotice, TransferOwnershipDialog } from "./owner-transfer";
import { useAccountOwner } from "./owner-transfer-api";
import { OneTimeTokenSecret } from "@/pages/settings/shared/one-time-token-secret";
import { useI18n } from "@/lib/i18n/useI18n";
import {
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";

import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";

import { PASSWORD_MIN_LENGTH, passwordRequirements } from "@/lib/auth/password-policy";
import { hasCapability } from "@/lib/auth/capabilities";
import { sessionPermissions } from "@/lib/auth/permissions";
import { useAuth } from "@/lib/auth/useAuth";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  deleteUser,
  fetchUsersCollection,
  forceResetUser,
  removeAccountMember,
  SENT_INVITATIONS_QUERY_KEY,
  setTemporaryUserPassword,
  unlockUser,
  updateUser,
  updateUserAuthenticator,
} from "@/pages/settings/shared/api";
import {
  AdvancedTableFilters,
  DsAlert,
  PageContainer,
  Pagination,
  RowActionMenu,
  DsPageHeader,
} from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import type { UserFilters, UserRecord } from "@/pages/settings/shared/types";
import {
  EMPTY_EDITOR,
  initials,
  userStatusLabel,
  editorForUser,
  editorValidationError,
  persistUserEditor,
} from "./user-editor-helpers";


type UserFilterUpdate = Partial<UserFilters> & { userView?: string };
type UserFilterUpdater = (
  next: UserFilterUpdate,
  resetPage?: boolean,
) => void;

function UsersAccessDenied() {
  const { t } = useI18n();
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={t("react.settings.manage_who_can_access_flow_steward_their_roles_and_how_they_sign_in", "Manage who can access Flow Steward, their roles and how they sign in.")}
        title={t("react.settings.users_access", "Users & access")}
      />
      <article className="fs-card">
        <div className="fs-card-body">
          <DsAlert title={t("react.settings.administrator_access_required", "Administrator access required")}>
            {t("react.settings.you_do_not_have_permission_to_view_this_inventory_ask_an_administrator_to_update_your_role", "You do not have permission to view this inventory. Ask an administrator to update your role.")} </DsAlert>
        </div>
      </article>
    </PageContainer>
  );
}

function UsersFeedback({
  feedback,
}: Readonly<{
  feedback: { tone: "success" | "danger"; message: string } | null;
}>) {
  const { t } = useI18n();
  if (!feedback) {
    return null;
  }
  return (
    <DsAlert
      tone={feedback.tone}
      title={
        feedback.tone === "success"
          ? t("react.settings.access_updated", "Access updated")
          : t("react.settings.the_user_update_was_not_saved", "The user update was not saved")
      }
    >
      {feedback.message}
    </DsAlert>
  );
}

/** The app path of a person's access page, or "" without one. */
function accessPageOf(path: string, userId: string): string {
  return path ? `${path}?item=${encodeURIComponent(userId)}` : "";
}

function UserInventoryRow({
  accessPath,
  roleSummary,
  adminRoleLabel,
  authUserId,
  busyUserId,
  focused,
  onConfirmAction,
  onEdit,
  onImmediateAction,
  onPassword,
  onTransfer,
  owner,
  rowMenu,
  setRowMenu,
  user,
  viewStatusLabel,
}: Readonly<{
  /** A module's page for the person's access (its app path), or "". */
  accessPath: string;
  /** How a module words the person's role here (with its exceptions), if it does. */
  roleSummary?: UserRoleSummary;
  adminRoleLabel?: string;
  authUserId?: string;
  busyUserId: string;
  focused: boolean;
  onConfirmAction: (kind: ConfirmActionKind, user: UserRecord) => void;
  onEdit: (user: UserRecord) => void;
  onImmediateAction: (kind: "unlock" | "activate", user: UserRecord) => void;
  onPassword: (user: UserRecord) => void;
  onTransfer: (user: UserRecord) => void;
  /** The company owner (ADR 0085): who it is, and whether the signed-in person is. */
  owner: { userId: string; viewerIsOwner: boolean };
  rowMenu: UserRecord | null;
  setRowMenu: Dispatch<SetStateAction<UserRecord | null>>;
  user: UserRecord;
  viewStatusLabel?: string;
}>) {
  const { t } = useI18n();
  const statusLabel = viewStatusLabel && busyUserId !== user.id
    ? viewStatusLabel
    : userStatusLabel(user, busyUserId, t);
  const requirementAction = user.authenticator_required ? "unrequire" : "require";
  const isOwner = Boolean(owner.userId) && user.id === owner.userId;
  // Nobody but the owner changes the owner's role, name or sign-in, and nobody removes,
  // deactivates or deletes the owner (ADR 0085): no action is offered on their row.
  const protectedOwner = isOwner && user.id !== authUserId;
  const canManageAuthenticator = Boolean(authUserId && user.id !== authUserId && !user.deleted_at) && !isOwner;
  const canReceiveOwnership = owner.viewerIsOwner && !isOwner && user.is_active && user.roles.includes("admin");
  return (
    <tr aria-current={focused || undefined}>
      <td>
        <span className="fs-user-cell">
          <span className="fs-avatar">{initials(userLabel(user))}</span>
          <span className="fs-user-copy">
            <strong>{userLabel(user)}</strong>
            <span>{user.email}</span>
          </span>
        </span>
      </td>
      <td>
        <span className={`fs-badge ${user.is_active && !viewStatusLabel ? "green" : ""}`}>
          {statusLabel}
        </span>
      </td>
      <td>
        <span className="fs-badge-row">
          {roleSummary && !user.roles.includes("admin") ? (
            <span className="fs-badge" title={roleSummary.title || undefined}>
              {roleSummary.label}
            </span>
          ) : user.roles.length ? user.roles.map((role) => (
            <span className="fs-badge" key={role}>
              {roleLabel(role, t, adminRoleLabel)}
            </span>
          )) : (
            <span className="fs-badge">{t("react.settings.no_role_here", "No role here")}</span>
          )}
          {isOwner ? (
            <span className="fs-badge green" data-testid="user-owner-badge">{t("react.settings.owner", "Owner")}</span>
          ) : null}
        </span>
      </td>
      <td>{user.must_change_password ? t("react.settings.change_required", "Change required") : t("monitoring.table.current", "Current")}</td>
      <td className="fs-table-action-cell">
        {accessPath && !protectedOwner ? (
          <Link className="fs-button sm ghost" to={accessPageOf(accessPath, user.id)}>
            {t("settings.access.keys.columns.access", "Access")}
            <span className="sr-only">{`: ${userLabel(user)}`}</span>
          </Link>
        ) : null}
        {protectedOwner ? null : (
        <RowActionMenu
          label={t("react.settings.actions_for_value1", "Actions for {value1}", { value1: String(userLabel(user)) })}
          onOpenChange={(open) => setRowMenu(open ? user : null)}
          open={rowMenu?.id === user.id}
        >
          <div className="fs-row-menu-group">
            <span className="fs-row-menu-label">{t("settings.access.keys.columns.access", "Access")}</span>
            <button onClick={() => onEdit(user)} role="menuitem" type="button">
              {accessPath ? t("react.settings.edit_user", "Edit user") : t("react.settings.edit_access", "Edit access")} </button>
            {canReceiveOwnership ? (
              <button onClick={() => onTransfer(user)} role="menuitem" type="button">
                {t("react.settings.transfer_ownership", "Transfer ownership")} </button>
            ) : null}
          </div>
          <div className="fs-row-menu-separator" />
          <div className="fs-row-menu-group">
            <span className="fs-row-menu-label">{t("react.settings.sign_in", "Sign-in")}</span>
            <button
              onClick={() => onPassword(user)}
              role="menuitem"
              type="button"
            >
              {t("react.settings.set_temporary_password", "Set temporary password")} </button>
            <button
              onClick={() => onConfirmAction("reset-password", user)}
              role="menuitem"
              type="button"
            >
              {t("react.settings.require_password_reset", "Require password reset")} </button>
            <button
              onClick={() => onImmediateAction("unlock", user)}
              role="menuitem"
              type="button"
            >
              {t("react.settings.clear_sign_in_lockout", "Clear sign-in lockout")} </button>
            {canManageAuthenticator ? (
              <>
                <button onClick={() => onConfirmAction(requirementAction, user)} role="menuitem" type="button">
                  {userAuthenticatorActionLabel(requirementAction, t)}
                </button>
                <button className="danger" onClick={() => onConfirmAction("reset", user)} role="menuitem" type="button">
                  {userAuthenticatorActionLabel("reset", t)}
                </button>
              </>
            ) : null}
          </div>
          {isOwner ? null : (
            <>
              <div className="fs-row-menu-separator" />
              <div className="fs-row-menu-group">
                <span className="fs-row-menu-label">{t("react.settings.user_status", "User status")}</span>
                {user.is_active ? (
                  <button
                    className="danger"
                    onClick={() => onConfirmAction("deactivate", user)}
                    role="menuitem"
                    type="button"
                  >
                    {t("react.settings.deactivate_user", "Deactivate user")} </button>
                ) : (
                  <button
                    onClick={() => onImmediateAction("activate", user)}
                    role="menuitem"
                    type="button"
                  >
                    {t("react.settings.activate_user", "Activate user")} </button>
                )}
                {user.id !== authUserId ? (
                  <button
                    className="danger"
                    onClick={() => onConfirmAction("remove", user)}
                    role="menuitem"
                    type="button"
                  >
                    {t("react.settings.remove_from_this_company", "Remove from this company")} </button>
                ) : null}
                {user.id !== authUserId ? (
                  <button
                    className="danger"
                    onClick={() => onConfirmAction("delete", user)}
                    role="menuitem"
                    type="button"
                  >
                    {t("react.settings.delete_user", "Delete user")} </button>
                ) : null}
              </div>
            </>
          )}
        </RowActionMenu>
        )}
      </td>
    </tr>
  );
}

function UserTableState({
  filters,
  isError,
  isLoading,
  onRetry,
  userCount,
  viewRequested,
}: Readonly<{
  filters: UserFilters;
  isError: boolean;
  isLoading: boolean;
  onRetry: () => void;
  userCount: number;
  viewRequested: boolean;
}>) {
  const { t } = useI18n();
  const loaderShown = useLoaderDelay(isLoading);
  if (isLoading || loaderShown) {
    return loaderShown ? (
      <div className="fs-table-state">
        <DsLoader label={t("react.settings.loading_users", "Loading users")} variant="wide-block" />
      </div>
    ) : null;
  }
  if (isError) {
    return (
      <div className="fs-table-state">
        <strong>{t("react.settings.users_could_not_be_loaded", "Users could not be loaded")}</strong>
        <button className="fs-button" onClick={onRetry} type="button">
          {t("job_security.retry", "Retry")} </button>
      </div>
    );
  }
  if (userCount) {
    return null;
  }
  const filtered = Boolean(viewRequested || filters.search || filters.role || filters.status);
  return (
    <div className="fs-table-state">
      <strong>{filtered ? t("react.settings.no_users_match_these_filters", "No users match these filters") : t("react.settings.no_users_yet", "No users yet")}</strong>
      <span>
        {filtered
          ? t("react.settings.change_or_clear_the_active_filters", "Change or clear the active filters.")
          : t("react.settings.add_the_first_user_to_define_access", "Add the first user to define access.")}
      </span>
    </div>
  );
}

function UsersInventory({
  accessPath,
  roleSummaries,
  adminRoleLabel,
  authUserId,
  busyUserId,
  directoryViews,
  filters,
  focusedUserId,
  isError,
  isFetching,
  isLoading,
  onConfirmAction,
  onEdit,
  onImmediateAction,
  onPassword,
  onTransfer,
  owner,
  onRetry,
  rowMenu,
  selectedView,
  setRowMenu,
  total,
  updateFilters,
  users,
  viewRequested,
}: Readonly<{
  accessPath: string;
  roleSummaries: Readonly<Record<string, UserRoleSummary>>;
  adminRoleLabel?: string;
  authUserId?: string;
  busyUserId: string;
  directoryViews: readonly UserDirectoryView[];
  filters: UserFilters;
  focusedUserId: string | null;
  isError: boolean;
  isFetching: boolean;
  isLoading: boolean;
  onConfirmAction: (kind: ConfirmActionKind, user: UserRecord) => void;
  onEdit: (user: UserRecord) => void;
  onImmediateAction: (kind: "unlock" | "activate", user: UserRecord) => void;
  onPassword: (user: UserRecord) => void;
  onTransfer: (user: UserRecord) => void;
  owner: { userId: string; viewerIsOwner: boolean };
  onRetry: () => void;
  rowMenu: UserRecord | null;
  setRowMenu: Dispatch<SetStateAction<UserRecord | null>>;
  selectedView?: UserDirectoryView;
  total: number;
  updateFilters: UserFilterUpdater;
  users: UserRecord[];
  viewRequested: boolean;
}>) {
  const { t } = useI18n();
  return (
    <article className="fs-card fs-table-card">
      <div className="fs-table-toolbar">
        <AdvancedTableFilters
          disabled={isLoading || (isError && !viewRequested)}
          fields={[
            {
              key: "role",
              label: t("react.settings.role", "Role"),
              options: ROLE_OPTIONS.map((role) => ({
                value: role,
                label: roleLabel(role, t, adminRoleLabel),
              })),
            },
            {
              key: "status",
              label: t("account_settings.card.status", "Status"),
              options: [
                { value: "active", label: t("account_settings.status.active", "Active") },
                { value: "inactive", label: t("users.filter.inactive", "Inactive") },
                ...directoryViews.map((view) => ({ value: `view:${view.key}`, label: view.label })),
              ],
            },
          ]}
          onChange={(key, value) => {
            if (key === "role") {
              updateFilters({ role: value }, true);
              return;
            }
            const view = directoryViews.find(({ key: viewKey }) => value === `view:${viewKey}`);
            updateFilters({
              status: value === "active" || value === "inactive" ? value : "",
              userView: view?.key ?? "",
            }, true);
          }}
          onClear={() => updateFilters({ role: "", status: "", userView: "" }, true)}
          values={{ role: filters.role, status: selectedView ? `view:${selectedView.key}` : filters.status }}
        />
        <DsSearchInput
          aria-label={t("react.settings.search_users", "Search users")}
          onValueChange={(value) =>
            updateFilters({ search: value }, true)
          }
          placeholder={t("react.settings.search_users_2", "Search users…")}
          value={filters.search}
        />
        <span
          aria-live="polite"
          className="fs-management-result-announcement"
        >
          {t("react.settings.users_count", "Users: {count}", { count: total })}
        </span>
      </div>
      <div className="fs-table-scroll">
        <table
          aria-busy={isFetching}
          aria-label={t("react.settings.users_and_access", "Users and access")}
          className="fs-table fs-management-table"
        >
          <thead>
            <tr>
              <th>{t("trash.type.user", "User")}</th><th>{t("account_settings.card.status", "Status")}</th><th>{t("react.settings.role_here", "Role here")}</th>
              <th>{t("auth.common.password", "Password")}</th><th aria-label={t("monitoring.table.actions", "Actions")} />
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <UserInventoryRow
                accessPath={accessPath}
                roleSummary={roleSummaries[user.id]}
                adminRoleLabel={adminRoleLabel}
                authUserId={authUserId}
                busyUserId={busyUserId}
                focused={user.id === focusedUserId}
                key={user.id}
                onConfirmAction={onConfirmAction}
                onEdit={onEdit}
                onImmediateAction={onImmediateAction}
                onPassword={onPassword}
                onTransfer={onTransfer}
                owner={owner}
                rowMenu={rowMenu}
                setRowMenu={setRowMenu}
                user={user}
                viewStatusLabel={selectedView?.label}
              />
            ))}
          </tbody>
        </table>
        {viewRequested && !selectedView ? (
          <div className="fs-table-state">
            <strong>{t("react.settings.this_user_view_is_unavailable", "This user view is unavailable")}</strong>
            <button className="fs-button" onClick={() => updateFilters({ userView: "", search: "", role: "", status: "" }, true)} type="button">
              {t("react.settings.return_to_users", "Return to users")}
            </button>
          </div>
        ) : (
          <UserTableState
            filters={filters}
            isError={isError}
            isLoading={isLoading}
            onRetry={onRetry}
            userCount={users.length}
            viewRequested={viewRequested}
          />
        )}
      </div>
      <Pagination
        onPageChange={(page) => updateFilters({ page })}
        onPerPageChange={(perPage) => updateFilters({ perPage }, true)}
        page={filters.page}
        perPage={filters.perPage}
        total={total}
      />
    </article>
  );
}

export function SettingsUsersPage() {
  const { t } = useI18n();
  const auth = useAuth();
  const queryClient = useQueryClient();
  const viewRequested = new URLSearchParams(useLocation().search).has("user_view");
  const [params, setParams] = useFilterSearchParams("users", ["search", "role", "status"], !viewRequested);
  // Users & access needs users.manage (ADR 0076), the permission of /api/auth/users.
  const isAdmin = hasCapability(sessionPermissions(auth.session), "manage_users");
  // The company owner (ADR 0085): badge, protected actions and transfer offers.
  const ownerQuery = useAccountOwner(isAdmin);
  const accountId = auth.session?.user?.account_id ?? "";
  const adminRoleLabel = scopedAdminLabel(auth.session?.account_admin_labels, accountId, t);
  const userId = auth.session?.user?.id;
  const directoryViews = isAdmin && auth.session?.authenticated && accountId && userId
    ? userDirectoryViews(auth.session.settings_pages)
    : [];
  // A module may add roles to Add user and a page for each person's access.
  const accessExtension = isAdmin ? userAccessExtension(auth.session?.settings_pages ?? []) : null;
  const navigate = useNavigate();
  const companyName = normalizeAccountMemberships(auth.session?.user?.account_memberships).find((row) => row.accountId === accountId)?.accountName ?? "";
  const globalAdminOffered = Boolean(auth.session?.installation_admin);
  const selectedView = directoryViews.find(({ key }) => key === params.get("user_view"));
  const focusUserId = params.get("focus_user");
  const directoryFocus = directoryFocusUserId(focusUserId);
  const owner = { userId: ownerQuery.data?.owner_user_id || "", viewerIsOwner: Boolean(ownerQuery.data?.is_owner) };
  const filters: UserFilters = {
    search: params.get("search") || "",
    role: params.get("role") || "",
    status: !viewRequested && (params.get("status") === "active" || params.get("status") === "inactive") ? params.get("status") as "active" | "inactive" : "",
    page: Math.max(1, Number(params.get("page") || 1)),
    perPage: [5, 10, 20, 50].includes(Number(params.get("per_page"))) ? Number(params.get("per_page")) : 5,
  };
  function updateFilters(next: UserFilterUpdate, resetPage = false) {
    const merged = { ...filters, ...next, ...(resetPage ? { page: 1 } : {}) };
    const updated = new URLSearchParams(params);
    const entries: Array<[string, string | number]> = [["search", merged.search], ["role", merged.role], ["status", merged.status], ["page", merged.page], ["per_page", merged.perPage]];
    entries.forEach(([key, value]) => { if (value === "" || (key === "page" && value === 1) || (key === "per_page" && value === 5)) updated.delete(key); else updated.set(key, String(value)); });
    if (next.userView === "") updated.delete("user_view");
    else if (next.userView) updated.set("user_view", next.userView);
    if (next.search !== undefined || next.role !== undefined || next.status !== undefined || next.userView !== undefined) {
      updated.delete("focus_user");
    }
    setParams(updated, { replace: true });
  }

  const inventoryQuery = useQuery({
    queryKey: ["settings", "users", filters],
    queryFn: () => fetchUsersCollection(filters),
    enabled: isAdmin && !viewRequested,
    placeholderData: (previous) => previous,
  });
  const directoryQuery = useQuery({
    queryKey: ["settings", "users", "directory-view", accountId, userId, selectedView?.key, selectedView?.sourcePath, directoryFocus, filters],
    queryFn: selectedView ? ({ signal }) => fetchUserDirectoryView(selectedView, filters, accountId, directoryFocus, signal) : skipToken,
    gcTime: 0,
    retry: false,
  });
  const usersQuery = viewRequested ? directoryQuery : inventoryQuery;

  const [rowMenu, setRowMenu] = useState<UserRecord | null>(null);
  const [editorMode, setEditorMode] = useState<"closed" | "add" | "edit">("closed");
  const [editingUser, setEditingUser] = useState<UserRecord | null>(null);
  const [editor, setEditor] = useState<EditorState>(EMPTY_EDITOR);
  const [editorError, setEditorError] = useState("");
  const [saving, setSaving] = useState(false);
  const [passwordUser, setPasswordUser] = useState<UserRecord | null>(null);
  const [temporaryPassword, setTemporaryPassword] = useState("");
  const [temporaryRequireChange, setTemporaryRequireChange] = useState(true);
  const [confirmAction, setConfirmAction] = useState<ConfirmAction | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "danger"; message: string } | null>(null);
  const [busyUserId, setBusyUserId] = useState("");
  const [addingExisting, setAddingExisting] = useState(false);
  // ADR 0085: without system email, the link of a new invitation is shown here once.
  const [invitationLink, setInvitationLink] = useState("");
  const [transferUser, setTransferUser] = useState<UserRecord | null>(null);
  const roleOptionsPath = accessExtension?.roleOptionsPath ?? "";
  const roleChoicesQuery = useQuery({
    queryKey: ["settings", "users", "role-choices", roleOptionsPath, accountId],
    queryFn: async ({ signal }) => normalizeUserRoleChoices(await fetchJson<unknown>(roleOptionsPath, { signal }), ["viewer", "operator", "admin"]),
    enabled: editorMode === "add" && Boolean(roleOptionsPath),
    retry: false,
  });
  const roleChoices = roleChoicesQuery.data ?? [];
  const roleSummaryPath = accessExtension?.roleSummaryPath ?? "";
  const roleSummaryQuery = useQuery({
    queryKey: ["settings", "users", "role-summaries", roleSummaryPath, accountId],
    queryFn: async ({ signal }) => normalizeUserRoleSummaries(await fetchJson<unknown>(roleSummaryPath, { signal })),
    enabled: Boolean(roleSummaryPath),
    retry: false,
  });

  function openAdd() { setEditorMode("add"); setEditingUser(null); setEditor({ ...EMPTY_EDITOR }); setEditorError(""); setFeedback(null); }
  function openEdit(user: UserRecord) { setEditorMode("edit"); setEditingUser(user); setEditor(editorForUser(user)); setEditorError(""); setFeedback(null); setRowMenu(null); }
  function closeEditor() { if (!saving) { setEditorMode("closed"); setEditingUser(null); setEditorError(""); } }

  async function refreshUsers() { await queryClient.invalidateQueries({ queryKey: ["settings", "users"] }); }

  async function saveEditor(event: React.SubmitEvent<HTMLFormElement> | null, setUpAccess = false) {
    event?.preventDefault();
    const validationError = editorValidationError(editor, editorMode, t);
    if (validationError) {
      setEditorError(validationError);
      return;
    }
    setSaving(true); setEditorError("");
    try {
      const extension = accessExtension?.roleApplyPath ? { applyPath: accessExtension.roleApplyPath, choices: roleChoices } : undefined;
      const { message, invitationLink: link, userId: createdId } = await persistUserEditor(editorMode, editor, editingUser, t, extension);
      setFeedback({ tone: "success", message });
      setInvitationLink(link);
      if (link) ignoreAsyncResult(queryClient.invalidateQueries({ queryKey: SENT_INVITATIONS_QUERY_KEY }));
      setEditorMode("closed"); setEditingUser(null); await refreshUsers();
      const accessPage = setUpAccess && createdId ? accessPageOf(accessExtension?.accessPagePath ?? "", createdId) : "";
      if (accessPage) ignoreAsyncResult(navigate(accessPage));
    } catch (error) { setEditorError(error instanceof Error ? error.message : t("react.settings.the_user_update_was_not_saved", "The user update was not saved.")); }
    finally { setSaving(false); }
  }

  async function saveTemporaryPassword(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!passwordUser) return;
    if (Array.from(temporaryPassword).length < PASSWORD_MIN_LENGTH) {
      setFeedback({ tone: "danger", message: passwordRequirements(t) });
      return;
    }
    setSaving(true);
    try { await setTemporaryUserPassword(passwordUser.id, temporaryPassword, temporaryRequireChange); setFeedback({ tone: "success", message: t("react.settings.temporary_password_set_for_value1", "Temporary password set for {value1}.", { value1: String(userLabel(passwordUser)) }) }); setPasswordUser(null); setTemporaryPassword(""); setTemporaryRequireChange(true); await refreshUsers(); }
    catch (error) { setFeedback({ tone: "danger", message: error instanceof Error ? error.message : t("react.settings.temporary_password_could_not_be_set", "Temporary password could not be set.") }); }
    finally { setSaving(false); }
  }

  async function runImmediateAction(kind: "unlock" | "activate", user: UserRecord) {
    setBusyUserId(user.id); setRowMenu(null); setFeedback(null);
    try {
      if (kind === "unlock") {
        await unlockUser(user.id);
      } else {
        await updateUser(user.id, { is_active: true });
        ignoreAsyncResult(queryClient.invalidateQueries({ queryKey: ["shell", "module-notices"] }));
      }
      setFeedback({ tone: "success", message: kind === "unlock" ? t("react.settings.sign_in_lockout_cleared_for_value1", "Sign-in lockout cleared for {value1}.", { value1: String(userLabel(user)) }) : t("react.settings.value1_was_activated", "{value1} was activated.", { value1: String(userLabel(user)) }) });
      await refreshUsers();
    } catch (error) { setFeedback({ tone: "danger", message: error instanceof Error ? error.message : t("react.settings.the_action_could_not_be_completed", "The action could not be completed.") }); }
    finally { setBusyUserId(""); }
  }

  async function confirmUserAction() {
    if (!confirmAction || saving) return;
    const { kind, user } = confirmAction;
    const authenticatorAction = isUserAuthenticatorAction(kind);
    const value1 = userLabel(user);
    setSaving(true);
    if (confirmAction.error) setConfirmAction({ kind, user });
    try {
      let message: string;
      if (authenticatorAction) {
        await updateUserAuthenticator(user.id, kind);
        switch (kind) {
          case "require":
            message = t("react.settings.authenticator_required_for_value1", "An authenticator is now required for {value1}.", { value1 });
            break;
          case "unrequire":
            message = t("react.settings.individual_authenticator_requirement_removed_for_value1", "The individual authenticator requirement was removed for {value1}.", { value1 });
            break;
          case "reset":
            message = t("react.settings.authenticator_reset_for_value1", "Authenticator reset for {value1}. Active sessions were revoked.", { value1 });
            break;
        }
      } else if (kind === "reset-password") {
        await forceResetUser(user.id);
        message = t("react.settings.value1_must_reset_their_password_other_sessions_were_revoked", "{value1} must reset their password. Other sessions were revoked.", { value1 });
      } else if (kind === "remove") {
        await removeAccountMember(user.id);
        message = t("react.settings.value1_was_removed_from_this_company", "{value1} was removed from this company.", { value1 });
      } else if (kind === "delete") {
        await deleteUser(user.id);
        message = t("react.settings.value1_was_deleted", "{value1} was deleted.", { value1 });
      } else {
        await updateUser(user.id, { is_active: false });
        message = t("react.settings.value1_was_deactivated", "{value1} was deactivated.", { value1 });
      }
      setFeedback({ tone: "success", message });
      setConfirmAction(null);
      await refreshUsers();
    } catch (error) {
      const message = error instanceof Error ? error.message : t("react.settings.the_action_could_not_be_completed", "The action could not be completed.");
      if (authenticatorAction) setConfirmAction({ kind, user, error: message });
      else setFeedback({ tone: "danger", message });
    } finally {
      setSaving(false);
    }
  }

  if (!isAdmin) {
    return <UsersAccessDenied />;
  }

  const users = viewRequested && usersQuery.isError ? [] : usersQuery.data?.users ?? [];
  const total = viewRequested && usersQuery.isError ? 0 : usersQuery.data?.total ?? 0;
  const openPassword = (user: UserRecord) => {
    setPasswordUser(user);
    setRowMenu(null);
    setTemporaryPassword("");
    setTemporaryRequireChange(true);
  };
  const openConfirmation = (
    kind: ConfirmActionKind,
    user: UserRecord,
  ) => {
    if (isUserAuthenticatorAction(kind)) setFeedback(null);
    setConfirmAction({ kind, user });
    setRowMenu(null);
  };
  const closeConfirmation = () => setConfirmAction(null);

  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <>
            <button className="fs-button" onClick={() => { setAddingExisting(true); setFeedback(null); }} type="button">
              {t("react.settings.add_an_existing_person", "Add an existing person")} </button>
            <button className="fs-button primary" onClick={openAdd} type="button">
              {t("react.settings.add_user", "Add user")} </button>
          </>
        }
        description={t("react.settings.manage_who_can_access_flow_steward_their_roles_and_how_they_sign_in", "Manage who can access Flow Steward, their roles and how they sign in.")}
        title={t("react.settings.users_access", "Users & access")}
      />
      <UsersFeedback feedback={feedback} />
      <OwnerTransferNotice
        onDone={(message) => setFeedback({ tone: "success", message })}
        onError={(message) => setFeedback({ tone: "danger", message })}
      />
      <OneTimeTokenSecret
        copiedMessage={t("react.settings.invitation_link_copied", "Invitation link copied.")}
        copyLabel={t("react.settings.copy_invitation_link", "Copy invitation link")}
        label={t("react.settings.invitation_link", "Invitation link")}
        notice={t("react.settings.invitation_link_shown_once", "Email is not set up, so send this link to the person yourself. It is shown only now and works once.")}
        onHide={() => setInvitationLink("")}
        secret={invitationLink}
        title={t("react.settings.invitation_link", "Invitation link")}
      />
      <UsersInventory
        accessPath={accessExtension?.accessPagePath ?? ""}
        roleSummaries={roleSummaryQuery.data ?? {}}
        adminRoleLabel={adminRoleLabel}
        authUserId={auth.session?.user?.id}
        busyUserId={busyUserId}
        directoryViews={directoryViews}
        filters={filters}
        focusedUserId={usersQuery.isPlaceholderData ? null : viewRequested ? directoryFocus : focusUserId}
        isError={usersQuery.isError}
        isFetching={usersQuery.isFetching}
        isLoading={usersQuery.isLoading}
        onConfirmAction={openConfirmation}
        onEdit={openEdit}
        onImmediateAction={(kind, user) =>
          ignoreAsyncResult(runImmediateAction(kind, user))
        }
        onPassword={openPassword}
        onTransfer={(user) => { setTransferUser(user); setRowMenu(null); setFeedback(null); }}
        owner={owner}
        onRetry={() => ignoreAsyncResult(usersQuery.refetch())}
        rowMenu={rowMenu}
        selectedView={selectedView}
        setRowMenu={setRowMenu}
        total={total}
        updateFilters={updateFilters}
        users={users}
        viewRequested={viewRequested}
      />
      <TransferOwnershipDialog
        onClose={() => setTransferUser(null)}
        onOffered={(message) => { setTransferUser(null); setFeedback({ tone: "success", message }); }}
        user={transferUser}
      />
      <PendingInvitations
        adminRoleLabel={adminRoleLabel}
        onCancelled={(invitation) =>
          setFeedback({ tone: "success", message: t("react.settings.invitation_to_value1_was_cancelled", "The invitation to {value1} was cancelled.", { value1: invitation.email }) })
        }
        onError={(message) => setFeedback({ tone: "danger", message })}
      />
      <UserEditorDialog
        adminRoleLabel={adminRoleLabel}
        authUserId={auth.session?.user?.id}
        companyName={companyName}
        editingUser={editingUser}
        editor={editor}
        editorError={editorError}
        editorMode={editorMode}
        globalAdminOffered={globalAdminOffered}
        onClose={closeEditor}
        onSetUpAccess={accessExtension?.accessPagePath ? () => ignoreAsyncResult(saveEditor(null, true)) : undefined}
        onSubmit={(event) => ignoreAsyncResult(saveEditor(event))}
        roleChoices={roleChoices}
        rolesElsewhere={Boolean(accessExtension?.accessPagePath)}
        saving={saving}
        setEditor={setEditor}
      />
      <TemporaryPasswordDialog
        onClose={() => setPasswordUser(null)}
        onSubmit={(event) => ignoreAsyncResult(saveTemporaryPassword(event))}
        passwordUser={passwordUser}
        saving={saving}
        setTemporaryPassword={setTemporaryPassword}
        setTemporaryRequireChange={setTemporaryRequireChange}
        temporaryPassword={temporaryPassword}
        temporaryRequireChange={temporaryRequireChange}
      />
      <AddExistingPersonDialog
        adminRoleLabel={adminRoleLabel}
        onAdded={(person) => {
          setAddingExisting(false);
          setFeedback({ tone: "success", message: t("react.settings.value1_was_added_to_this_company", "{value1} was added to this company.", { value1: person.display_name || person.email }) });
          ignoreAsyncResult(refreshUsers());
        }}
        onClose={() => setAddingExisting(false)}
        onInvited={(message, link) => {
          setAddingExisting(false);
          setFeedback({ tone: "success", message });
          setInvitationLink(link);
          ignoreAsyncResult(queryClient.invalidateQueries({ queryKey: SENT_INVITATIONS_QUERY_KEY }));
        }}
        open={addingExisting}
      />
      <ConfirmUserActionDialog
        confirmAction={confirmAction}
        onClose={closeConfirmation}
        onConfirm={() => ignoreAsyncResult(confirmUserAction())}
        saving={saving}
      />
    </PageContainer>
  );
}
