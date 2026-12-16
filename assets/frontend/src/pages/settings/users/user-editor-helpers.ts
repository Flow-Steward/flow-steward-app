import { highestSystemRole, userLabel, type EditorState, type EditorMode } from "./user-form-model";
import { PASSWORD_MIN_LENGTH, passwordRequirements } from "@/lib/auth/password-policy";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { stringFromUnknownValue } from "@/lib/utils/unknown-values";
import { fetchJson } from "@/lib/http/client";
import type { UserRoleChoice } from "@/lib/auth/module-settings-metadata";
import { createUser, updateUser } from "@/pages/settings/shared/api";
import type { CreateUserInput, UpdateUserInput, UserRecord } from "@/pages/settings/shared/types";

export const EMPTY_EDITOR: EditorState = {
  displayName: "",
  email: "",
  password: "",
  role: "viewer",
  globalAdmin: false,
  active: true,
  mustChangePassword: true,
};

export function initials(value: string) {
  return value.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase()).join("") || "U";
}

export function userStatusLabel(user: UserRecord, busyUserId: string, t: I18nContextValue["t"] = fallbackContext.t): string {
  if (busyUserId === user.id) {
    return t("react.settings.updating", "Updating…");
  }
  return user.is_active ? t("account_settings.status.active", "Active") : t("users.filter.inactive", "Inactive");
}

export function editorForUser(user: UserRecord): EditorState {
  return {
    displayName: user.display_name,
    email: user.email,
    password: "",
    role: highestSystemRole(user.roles) || "viewer",
    globalAdmin: false,
    active: user.is_active,
    mustChangePassword: user.must_change_password,
  };
}

export function editorValidationError(
  editor: EditorState,
  mode: EditorMode, t: I18nContextValue["t"] = fallbackContext.t,
): string {
  if (!editor.displayName.trim()) return t("react.settings.display_name_is_required", "Display name is required.");
  if (!editor.role && !editor.globalAdmin) return t("react.settings.choose_a_role", "Choose a role.");
  if (mode === "add" && !editor.email.includes("@")) {
    return t("react.auth.enter_a_valid_email", "Enter a valid email.");
  }
  if (mode === "add" && Array.from(editor.password).length < PASSWORD_MIN_LENGTH) {
    return passwordRequirements(t);
  }
  return "";
}

/** The system role a person is created with: Global admin, a system role, or a module role's base. */
export function createdRole(editor: EditorState, choices: readonly UserRoleChoice[] = []): string {
  if (editor.globalAdmin) return "admin";
  return choices.find((choice) => choice.value === editor.role)?.baseRole ?? editor.role;
}

export function createUserPayload(editor: EditorState, choices: readonly UserRoleChoice[] = []): CreateUserInput {
  return {
    display_name: editor.displayName.trim(),
    email: editor.email.trim(),
    password: editor.password,
    role: createdRole(editor, choices),
    is_active: editor.active,
    must_change_password: editor.mustChangePassword,
  };
}

export function updateUserPayload(editor: EditorState, user: UserRecord): UpdateUserInput {
  const initial = editorForUser(user);
  const payload: UpdateUserInput = {};
  if (editor.displayName.trim() !== initial.displayName) payload.display_name = editor.displayName.trim();
  if (editor.role !== initial.role) payload.role = editor.role;
  if (editor.active !== initial.active) payload.is_active = editor.active;
  if (editor.mustChangePassword !== initial.mustChangePassword) payload.must_change_password = editor.mustChangePassword;
  return payload;
}

/** What saving the editor said, an invitation link to show once, and the new person's id. */
export type PersistedUserEditor = { message: string; invitationLink: string; userId?: string };

/** A module role chosen in the editor and the path that gives it (a module's `user_access`). */
export type UserRoleExtension = { applyPath: string; choices: readonly UserRoleChoice[] };

export async function persistUserEditor(
  mode: EditorMode,
  editor: EditorState,
  editingUser: UserRecord | null,
  t: I18nContextValue["t"],
  extension?: UserRoleExtension,
): Promise<PersistedUserEditor> {
  if (mode === "add") {
    const choices = extension?.choices ?? [];
    const result = await createUser(createUserPayload(editor, choices));
    if (!result.user && result.message) {
      // ADR 0085: the address was taken, so the person was invited instead; the
      // answer never says whether they exist.
      return {
        message: t("react.settings.if_this_person_exists_they_will_get_an_invitation", "If this person exists, they will get an invitation."),
        invitationLink: String(result.invitation_link || "").trim(),
      };
    }
    const warnings = Array.isArray(result.warnings)
      ? result.warnings.filter((warning): warning is string => typeof warning === "string" && Boolean(warning.trim()))
      : [];
    const userId = stringFromUnknownValue(result.user?.id).trim();
    const chosen = editor.globalAdmin ? undefined : choices.find((choice) => choice.value === editor.role);
    if (chosen && extension?.applyPath && userId) {
      // The module gives its own role once Core created the person with its base role.
      try {
        await fetchJson(extension.applyPath, { method: "POST", body: JSON.stringify({ user_id: userId, role: chosen.value }) });
      } catch (error) {
        warnings.push(
          t("react.settings.user_added_role_not_given", "The role {role} was not given: {reason}", {
            role: chosen.label,
            reason: error instanceof Error ? error.message : "",
          }),
        );
      }
    }
    return {
      message: [t("react.settings.user_added_feedback", "{name} was added.", { name: editor.displayName.trim() }), ...warnings].join(" "),
      invitationLink: "",
      userId,
    };
  }
  if (!editingUser) {
    throw new Error(t("react.settings.choose_user_access_save", "Choose a user before saving access changes."));
  }
  const payload = updateUserPayload(editor, editingUser);
  if (!Object.keys(payload).length) {
    throw new Error(t("react.settings.change_setting_before_save", "Change at least one setting before saving."));
  }
  const result = await updateUser(editingUser.id, payload);
  if (
    payload.display_name !== undefined
    && stringFromUnknownValue(result.user?.display_name).trim() !== payload.display_name
  ) {
    throw new Error(t("react.settings.saved_display_name_mismatch", "The saved display name did not match the submitted value."));
  }
  return {
    message: t("react.settings.user_access_updated", "Access for {name} was updated.", { name: userLabel(editingUser) }),
    invitationLink: "",
  };
}
