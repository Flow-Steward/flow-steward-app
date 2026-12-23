import type { Dispatch, SetStateAction } from "react";
import { roleLabel } from "@/lib/auth/account-role-labels";
import { useI18n } from "@/lib/i18n/useI18n";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { DsAlert, DsCheckbox, DsDialog, DsRadio, DsSelect, RequiredLabel, SensitiveInput } from "@/components/shared/design-system";
import type { UserRoleChoice } from "@/lib/auth/module-settings-metadata";
import { PASSWORD_MIN_LENGTH, passwordRequirements } from "@/lib/auth/password-policy";
import { Button } from "@/components/ui/button";
import type { UserRecord } from "@/pages/settings/shared/types";
import {
  ROLE_OPTIONS,
  isUserAuthenticatorAction,
  userAuthenticatorActionLabel,
  userLabel,
  type ConfirmAction,
  type ConfirmActionKind,
  type EditorMode,
  type EditorState,
} from "./user-form-model";

function userEditorSubmitLabel(addingUser: boolean, t: I18nContextValue["t"] = fallbackContext.t): string {
  return addingUser ? t("react.settings.add_user", "Add user") : t("react.settings.save_changes", "Save changes");
}


/** What a role can do, in one line: a higher role includes everything below it. */
function roleDescription(role: string, t: I18nContextValue["t"] = fallbackContext.t): string {
  if (role === "admin") return t("react.settings.role_admin_description", "Sets everything up: users, extensions, projects, workflows and secrets.");
  if (role === "operator") return t("react.settings.role_operator_description", "Does the work: starts workflows, decides approvals and updates passwords in secrets.");
  if (role === "viewer") return t("react.settings.role_viewer_description", "Sees history, results and files, and changes nothing.");
  return "";
}

/** One role among the system roles, each with what it can do. */
export function UserRoleField({
  adminRoleLabel,
  name,
  onChange,
  role,
}: Readonly<{ adminRoleLabel?: string; name: string; onChange: (role: string) => void; role: string }>) {
  const { t } = useI18n();
  return (
    <div className="fs-role-grid">
      {ROLE_OPTIONS.map((option) => (
        <DsRadio
          checked={role === option}
          key={option}
          name={name}
          onChange={() => onChange(option)}
          value={option}
        >
          <strong>{roleLabel(option, t, adminRoleLabel)}</strong>
          <small>{roleDescription(option, t)}</small>
        </DsRadio>
      ))}
    </div>
  );
}

/**
 * The role a new person gets in the acting company: a dropdown of the system roles
 * and the roles a module offers, with what the chosen one does in one line under it.
 * Administrator is offered here only where it is not Global admin (the installation
 * company offers that as its own tick, to an installation administrator).
 */
export function UserRoleSelect({
  adminRoleLabel,
  choices,
  companyName,
  disabled,
  offerAdmin,
  onChange,
  role,
}: Readonly<{
  adminRoleLabel?: string;
  choices: readonly UserRoleChoice[];
  companyName: string;
  disabled: boolean;
  offerAdmin: boolean;
  onChange: (role: string) => void;
  role: string;
}>) {
  const { t } = useI18n();
  // When the offered roles come in groups, the built-in ones head the list as the first group.
  const builtInGroup = choices.some((choice) => choice.group) ? t("react.settings.role_group_default", "Default roles") : undefined;
  const offered = choices.map((choice) => ({ value: choice.value, label: choice.label, description: choice.description, group: choice.group || builtInGroup }));
  const options = [
    ...ROLE_OPTIONS.filter((option) => offerAdmin || option !== "admin").map((option) => ({
      value: option,
      label: roleLabel(option, t, adminRoleLabel),
      description: roleDescription(option, t),
      group: builtInGroup,
    })),
    ...offered.filter((option) => option.group === builtInGroup),
    ...offered.filter((option) => option.group !== builtInGroup),
  ];
  const chosen = options.find((option) => option.value === role);
  const label = companyName
    ? t("react.settings.role_in_company", "Role in {company}", { company: companyName })
    : t("react.settings.role", "Role");
  return (
    <div className="fs-field">
      <RequiredLabel>{label}</RequiredLabel>
      <DsSelect ariaLabel={label} disabled={disabled} id="user-role" onChange={onChange} options={options} value={chosen ? role : ""} />
      {chosen?.description ? <span className="fs-field-helper">{chosen.description}</span> : null}
    </div>
  );
}

function confirmUserActionLabel(kind: ConfirmActionKind, t: I18nContextValue["t"] = fallbackContext.t): string {
  if (isUserAuthenticatorAction(kind)) return userAuthenticatorActionLabel(kind, t);
  if (kind === "reset-password") return t("react.settings.require_reset", "Require reset");
  if (kind === "remove") return t("react.settings.remove_from_this_company", "Remove from this company");
  return kind === "delete" ? t("react.settings.delete_user", "Delete user") : t("react.settings.deactivate_user", "Deactivate user");
}

export function UserIdentityFields({
  addingUser,
  editor,
  setEditor,
}: Readonly<{
  addingUser: boolean;
  editor: EditorState;
  setEditor: Dispatch<SetStateAction<EditorState>>;
}>) {
  const { t } = useI18n();
  return (
    <>
      <div className="fs-form-grid">
        <label className="fs-field">
          <RequiredLabel>{t("react.settings.display_name", "Display name")}</RequiredLabel>
          <input
            autoComplete="name"
            className="fs-input"
            id="user-display-name"
            name="display-name"
            onChange={(event) =>
              setEditor((value) => ({
                ...value,
                displayName: event.target.value,
              }))
            }
            placeholder={t("react.settings.e_g_alex_morgan", "e.g. Alex Morgan")}
            required
            value={editor.displayName}
          />
        </label>
        <label className="fs-field">
          <RequiredLabel>{t("react.settings.email_address", "Email address")}</RequiredLabel>
          <input
            autoComplete="email"
            className="fs-input"
            id="user-email"
            name="email"
            onChange={(event) =>
              setEditor((value) => ({ ...value, email: event.target.value }))
            }
            readOnly={!addingUser}
            required
            type="email"
            value={editor.email}
          />
          {!addingUser ? (
            <span className="fs-field-helper">
              {t("react.settings.email_editing_is_not_supported_here", "Email editing is not supported here.")} </span>
          ) : null}
        </label>
      </div>
      {addingUser ? (
        <div className="fs-form-grid">
          <div className="fs-field">
            <RequiredLabel>{t("react.settings.temporary_password", "Temporary password")}</RequiredLabel>
            <SensitiveInput
              ariaLabel={t("react.settings.temporary_password", "Temporary password")}
              autoComplete="off"
              minLength={PASSWORD_MIN_LENGTH}
              name="temporary-password"
              onChange={(event) =>
                setEditor((value) => ({
                  ...value,
                  password: event.target.value,
                }))
              }
              required
              value={editor.password}
            />
            <span className="fs-field-helper">{passwordRequirements(t)}</span>
          </div>
        </div>
      ) : null}
    </>
  );
}

/** The person's one system role in this company (Edit user without a module's access block). */
export function UserRoleFieldset({
  adminRoleLabel,
  editingSelf,
  editor,
  setEditor,
}: Readonly<{
  adminRoleLabel?: string;
  editingSelf: boolean;
  editor: EditorState;
  setEditor: Dispatch<SetStateAction<EditorState>>;
}>) {
  const { t } = useI18n();
  return (
    <fieldset className="fs-field">
      <legend className="fs-field-label fs-required-label">
        {t("react.settings.role", "Role")}<span aria-hidden="true" className="fs-required">*</span>
      </legend>
      <UserRoleField
        adminRoleLabel={adminRoleLabel}
        name="user-role"
        onChange={(role) => setEditor((value) => ({ ...value, role }))}
        role={editor.role}
      />
      <span className="fs-field-helper">
        {t("react.settings.the_role_applies_in_this_company_only", "The role applies in this company only.")} </span>
      {editingSelf ? (
        <span className="fs-field-helper">
          {t("react.settings.changing_your_own_administrator_role_can_remove_access_to_this_page", "Changing your own administrator role can remove access to this page.")} </span>
      ) : null}
    </fieldset>
  );
}

/** Whether the person can sign in, and whether they must change their password. */
export function UserControlsFields({
  editor,
  setEditor,
}: Readonly<{
  editor: EditorState;
  setEditor: Dispatch<SetStateAction<EditorState>>;
}>) {
  const { t } = useI18n();
  return (
    <fieldset className="fs-field">
      <legend className="fs-field-label">{t("react.settings.initial_controls", "Initial controls")}</legend>
      <div className="fs-control-grid">
        <DsCheckbox
          checked={editor.active}
          onChange={(active) =>
            setEditor((value) => ({ ...value, active }))
          }
        >
          <strong>{t("account_settings.status.active", "Active")}</strong>
          <small>{t("react.settings.user_can_sign_in_immediately", "User can sign in immediately.")}</small>
        </DsCheckbox>
        <DsCheckbox
          checked={editor.mustChangePassword}
          onChange={(mustChangePassword) =>
            setEditor((value) => ({ ...value, mustChangePassword }))
          }
        >
          <strong>{t("react.settings.require_password_change", "Require password change")}</strong>
          <small>
            {t("react.settings.user_must_replace_the_temporary_password_at_next_sign_in", "User must replace the temporary password at next sign-in.")} </small>
        </DsCheckbox>
      </div>
    </fieldset>
  );
}

export function UserEditorDialog({
  adminRoleLabel,
  authUserId,
  companyName = "",
  editingUser,
  editor,
  editorError,
  editorMode,
  globalAdminOffered = false,
  onClose,
  onSetUpAccess,
  onSubmit,
  roleChoices = [],
  rolesElsewhere = false,
  saving,
  setEditor,
}: Readonly<{
  adminRoleLabel?: string;
  authUserId?: string;
  /** The acting company's name, shown in the role's label. */
  companyName?: string;
  editingUser: UserRecord | null;
  editor: EditorState;
  editorError: string;
  editorMode: EditorMode;
  /** An installation administrator in the installation company: Global admin is a tick. */
  globalAdminOffered?: boolean;
  onClose: () => void;
  /** Adds the person, then opens their access page (offered when a module has one). */
  onSetUpAccess?: () => void;
  onSubmit: (event: React.SubmitEvent<HTMLFormElement>) => void;
  /** Roles a module offers besides the system roles. */
  roleChoices?: readonly UserRoleChoice[];
  /** Roles are changed on the person's access page, not in Edit user. */
  rolesElsewhere?: boolean;
  saving: boolean;
  setEditor: Dispatch<SetStateAction<EditorState>>;
}>) {
  const { t } = useI18n();
  const addingUser = editorMode === "add";
  const editingUserLabel = editingUser ? userLabel(editingUser) : "user";
  const editTitle = rolesElsewhere
    ? t("react.settings.edit_user_value1", "Edit user {value1}", { value1: String(editingUserLabel) })
    : t("react.settings.edit_access_for_value1", "Edit access for {value1}", { value1: String(editingUserLabel) });
  return (
    <DsDialog
      busy={saving}
      closeLabel={
        addingUser ? t("react.settings.close_add_user_dialog", "Close add user dialog") : t("react.settings.close_edit_access_dialog", "Close edit access dialog")
      }
      description={
        addingUser
          ? t("react.settings.provision_a_user_directly_and_define_their_initial_access", "Provision a user directly and define their initial access.")
          : t("react.settings.update_roles_and_sign_in_controls", "Update roles and sign-in controls.")
      }
      eyebrow={t("react.settings.users_access", "Users & access")}
      footer={
        <>
          <button
            className="fs-button"
            disabled={saving}
            onClick={onClose}
            type="button"
          >
            {t("common.cancel", "Cancel")} </button>
          <Button
            busy={saving}
            busyLabel={t("react.settings.saving", "Saving…")}
            form="user-editor"
            type="submit"
            variant={addingUser && onSetUpAccess ? "secondary" : "primary"}
          >
            {userEditorSubmitLabel(addingUser, t)}
          </Button>
          {addingUser && onSetUpAccess ? (
            <Button busy={saving} busyLabel={t("react.settings.saving", "Saving…")} onClick={onSetUpAccess} type="button" variant="primary">
              {t("react.settings.add_and_set_up_access", "Add and set up access →")}
            </Button>
          ) : null}
        </>
      }
      onClose={onClose}
      open={editorMode !== "closed"}
      title={addingUser ? t("react.settings.add_user", "Add user") : editTitle}
      variant={addingUser ? "add-user" : "edit-user"}
    >
      <form
        aria-label={addingUser ? t("react.settings.add_user_form", "Add user form") : t("react.settings.edit_user_form", "Edit user form")}
        autoComplete="off"
        className="fs-dialog-form"
        id="user-editor"
        name={addingUser ? "add-user" : "edit-user"}
        noValidate
        onSubmit={onSubmit}
      >
        <UserIdentityFields
          addingUser={addingUser}
          editor={editor}
          setEditor={setEditor}
        />
        {addingUser ? (
          <div className="fs-field">
            <UserRoleSelect
              adminRoleLabel={adminRoleLabel}
              choices={roleChoices}
              companyName={companyName}
              disabled={saving || editor.globalAdmin}
              offerAdmin={!globalAdminOffered}
              onChange={(role) => setEditor((value) => ({ ...value, role }))}
              role={editor.role}
            />
            {globalAdminOffered ? (
              <DsCheckbox checked={editor.globalAdmin} onChange={(globalAdmin) => setEditor((value) => ({ ...value, globalAdmin }))}>
                <strong>{t("react.settings.role_installation_admin", "Global Admin")}</strong>
                <small>{t("react.settings.global_admin_description", "Manages the whole installation: every company, its people and settings.")}</small>
              </DsCheckbox>
            ) : null}
          </div>
        ) : rolesElsewhere ? null : (
          <UserRoleFieldset adminRoleLabel={adminRoleLabel} editingSelf={editingUser?.id === authUserId} editor={editor} setEditor={setEditor} />
        )}
        <UserControlsFields editor={editor} setEditor={setEditor} />
        {editorError ? (
          <DsAlert
            tone="danger"
            title={
              addingUser ? t("react.settings.user_could_not_be_added", "User could not be added") : t("react.settings.user_could_not_be_updated", "User could not be updated")
            }
          >
            {editorError}
          </DsAlert>
        ) : null}
      </form>
    </DsDialog>
  );
}

export function TemporaryPasswordDialog({
  onClose,
  onSubmit,
  passwordUser,
  saving,
  setTemporaryPassword,
  setTemporaryRequireChange,
  temporaryPassword,
  temporaryRequireChange,
}: Readonly<{
  onClose: () => void;
  onSubmit: (event: React.SubmitEvent<HTMLFormElement>) => void;
  passwordUser: UserRecord | null;
  saving: boolean;
  setTemporaryPassword: (value: string) => void;
  setTemporaryRequireChange: (value: boolean) => void;
  temporaryPassword: string;
  temporaryRequireChange: boolean;
}>) {
  const { t } = useI18n();
  return (
    <DsDialog
      busy={saving}
      closeLabel={t("react.settings.close_temporary_password_dialog", "Close temporary password dialog")}
      description={t("react.settings.the_user_will_receive_this_password_through_your_existing_provisioning_process", "The user will receive this password through your existing provisioning process.")}
      eyebrow={t("react.settings.sign_in", "Sign-in")}
      footer={
        <>
          <button
            className="fs-button"
            disabled={saving}
            onClick={onClose}
            type="button"
          >
            {t("common.cancel", "Cancel")} </button>
          <Button
            busy={saving}
            busyLabel={t("react.settings.saving", "Saving…")}
            form="temporary-password-form"
            type="submit"
            variant="primary"
          >
            {t("react.settings.set_password", "Set password")}
          </Button>
        </>
      }
      onClose={onClose}
      open={Boolean(passwordUser)}
      title={t("react.settings.set_temporary_password_for_value1", "Set temporary password for {value1}", { value1: String(passwordUser ? userLabel(passwordUser) : "user") })}
    >
      <form
        aria-label={t("react.settings.set_temporary_password_form", "Set temporary password form")}
        autoComplete="off"
        className="fs-dialog-form"
        id="temporary-password-form"
        name="set-temporary-password"
        noValidate
        onSubmit={onSubmit}
      >
        <div className="fs-field">
          <RequiredLabel>{t("react.settings.temporary_password", "Temporary password")}</RequiredLabel>
          <SensitiveInput
            ariaLabel={t("react.settings.temporary_password", "Temporary password")}
            autoComplete="off"
            minLength={PASSWORD_MIN_LENGTH}
            name="temporary-password"
            onChange={(event) => setTemporaryPassword(event.target.value)}
            required
            value={temporaryPassword}
          />
          <span className="fs-field-helper">{passwordRequirements(t)}</span>
        </div>
        <DsCheckbox
          checked={temporaryRequireChange}
          onChange={setTemporaryRequireChange}
        >
          {t("react.settings.require_password_change_at_next_sign_in", "Require password change at next sign-in")} </DsCheckbox>
      </form>
    </DsDialog>
  );
}

function authenticatorConfirmation(kind: ConfirmActionKind, value1: string, t: I18nContextValue["t"]) {
  switch (kind) {
    case "require":
      return {
        title: t("react.settings.require_authenticator_for_value1", "Require an authenticator for {value1}?", { value1 }),
        description: t("react.settings.value1_will_need_an_authenticator", "{value1} will need an authenticator app to sign in and will be prompted to set one up if needed.", { value1 }),
      };
    case "unrequire":
      return {
        title: t("react.settings.remove_individual_authenticator_requirement_for_value1", "Remove the individual authenticator requirement for {value1}?", { value1 }),
        description: t("react.settings.installation_or_enrollment_can_require_authenticator", "An installation-wide requirement or an existing setup can still require an authenticator code."),
      };
    case "reset":
      return {
        title: t("react.settings.reset_authenticator_for_value1", "Reset the authenticator for {value1}?", { value1 }),
        description: t("react.settings.value1_must_reenroll_authenticator", "{value1} must set up an authenticator app at their next sign-in.", { value1 }),
      };
    default:
      return null;
  }
}

export function ConfirmUserActionDialog({
  confirmAction,
  onClose,
  onConfirm,
  saving,
}: Readonly<{
  confirmAction: ConfirmAction | null;
  onClose: () => void;
  onConfirm: () => void;
  saving: boolean;
}>) {
  const { t } = useI18n();
  const reset = confirmAction?.kind === "reset-password";
  const deleting = confirmAction?.kind === "delete";
  const removing = confirmAction?.kind === "remove";
  const label = confirmAction ? userLabel(confirmAction.user) : "user";
  const authenticator = confirmAction ? authenticatorConfirmation(confirmAction.kind, label, t) : null;
  const resetAuthenticator = confirmAction?.kind === "reset";
  return (
    <DsDialog
      busy={saving}
      closeLabel={
        authenticator || removing
          ? t("react.settings.close_confirmation", "Close confirmation")
          : reset
            ? t("react.settings.close_password_reset_confirmation", "Close password reset confirmation")
            : deleting
              ? t("react.settings.close_delete_user_confirmation", "Close delete user confirmation")
              : t("react.settings.close_deactivate_user_confirmation", "Close deactivate user confirmation")
      }
      description={
        removing
          ? t("react.settings.value1_keeps_their_other_companies", "{value1} loses access to this company only and keeps their other companies, password and history.", { value1: label })
          : authenticator?.description ?? (reset
          ? t("react.settings.value1_must_choose_a_new_password_at_next_sign_in_other_active_sessions_will_be_revoked", "{value1} must choose a new password at next sign-in. Other active sessions will be revoked.", { value1: label })
          : deleting
            ? t("react.settings.value1_will_be_removed_from_the_user_inventory_historical_workflow_job_and_audit_records_are_retained", "{value1} will be removed from the user inventory. Historical workflow, job, and audit records are retained.", { value1: label })
            : t("react.settings.value1_will_no_longer_be_able_to_sign_in_existing_roles_are_retained", "{value1} will no longer be able to sign in. Existing roles are retained.", { value1: label }))
      }
      eyebrow={removing ? t("react.settings.users_access", "Users & access") : authenticator || reset ? t("react.settings.sign_in", "Sign-in") : deleting ? t("react.settings.delete_user", "Delete user") : t("react.settings.user_status", "User status")}
      footer={
        <>
          <button
            className="fs-button"
            disabled={saving}
            onClick={onClose}
            type="button"
          >
            {t("common.cancel", "Cancel")} </button>
          <Button
            busy={saving}
            busyLabel={t("react.settings.updating", "Updating…")}
            onClick={onConfirm}
            type="button"
            variant={reset || (authenticator && !resetAuthenticator) ? "primary" : "danger"}
          >
            {confirmUserActionLabel(confirmAction?.kind || "deactivate", t)}
          </Button>
        </>
      }
      onClose={onClose}
      open={Boolean(confirmAction)}
      title={removing ? t("react.settings.remove_value1_from_this_company", "Remove {value1} from this company?", { value1: String(label) }) : authenticator?.title ?? (reset ? t("react.settings.require_a_password_reset_for_value1", "Require a password reset for {value1}?", { value1: String(label) }) : deleting ? t("react.settings.delete_value1", "Delete {value1}?", { value1: String(label) }) : t("react.settings.deactivate_value1", "Deactivate {value1}?", { value1: String(label) }))}
      variant="confirm"
    >
      {resetAuthenticator ? (
        <DsAlert tone="warning" title={t("react.settings.authenticator_reset_effects", "The existing authenticator and recovery codes will stop working. All active sessions will end.")} />
      ) : null}
      {authenticator || removing ? null : (
        <DsAlert
          tone={reset ? "warning" : "danger"}
          title={
            reset
              ? t("react.settings.all_other_sessions_will_end", "All other sessions will end.")
              : deleting
                ? t("react.settings.active_sessions_and_personal_access_tokens_will_be_revoked", "Active sessions and personal access tokens will be revoked.")
                : t("react.settings.sign_in_access_stops_immediately", "Sign-in access stops immediately.")
          }
        >
          {reset
            ? t("react.settings.keep_this_user_informed_before_requiring_the_reset", "Keep this user informed before requiring the reset.")
            : deleting
              ? t("react.settings.this_action_cannot_be_reversed_from_the_user_inventory", "This action cannot be reversed from the user inventory.")
              : t("react.settings.if_this_is_your_own_account_you_may_lose_access_to_this_page", "If this is your own account, you may lose access to this page.")}
        </DsAlert>
      )}
      {confirmAction?.error ? (
        <DsAlert tone="danger" title={t("react.settings.authenticator_error", "Authenticator update failed")}>
          {confirmAction.error}
        </DsAlert>
      ) : null}
    </DsDialog>
  );
}
