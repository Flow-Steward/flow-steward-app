import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { DsAlert, DsCheckbox, DsSelect, RequiredLabel, type DsOption } from "@/components/shared/design-system";
import { DsAccordion } from "@/components/shared/ds-accordion";
import { Button } from "@/components/ui/button";
import { useFeature } from "@/lib/auth/features";
import { useI18n } from "@/lib/i18n/useI18n";

import { permissionGroups } from "./place-role-permissions";
import {
  createPlaceRole,
  deletePlaceRole,
  fetchPlaceRoles,
  projectAccessQueryKeys,
  updatePlaceRole,
  type PlacePermission,
  type PlaceRole,
  type PlaceRolePreset,
} from "./user-project-access-api";
import { SCOPED_ROLES_FEATURE } from "./user-project-access-model";

const EMPTY_ROLE = "empty";

function presetText(texts: Record<string, string> | undefined, locale: string): string {
  return texts?.[locale] || texts?.en || "";
}

/**
 * The company's own roles (ADR 0076 §8c): a role is a name and the place-level
 * permissions it holds, ticked in a matrix grouped by area. A preset fills the
 * boxes; the role is then the company's own editable copy. Who holds a role, and
 * where, is chosen per person in Edit access. Shown only while the account holds
 * the scoped roles feature; the module's routes need `users.manage`.
 */
export function PlaceRolesEditor() {
  const feature = useFeature(SCOPED_ROLES_FEATURE);
  if (!feature.enabled) return null;
  return <PlaceRolesCard base={feature.endpoint} />;
}

function PlaceRolesCard({ base }: Readonly<{ base: string }>) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const rolesQuery = useQuery({ queryKey: projectAccessQueryKeys.roles(base), queryFn: () => fetchPlaceRoles(base) });
  const roles = rolesQuery.data?.roles ?? [];
  const presets = rolesQuery.data?.presets ?? [];
  const permissions = rolesQuery.data?.permissions ?? [];
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [startFrom, setStartFrom] = useState<string>("");
  const chosenStart = startFrom || presets[0]?.id || EMPTY_ROLE;
  const refresh = () => queryClient.invalidateQueries({ queryKey: projectAccessQueryKeys.all(base) });
  const create = useMutation({
    mutationFn: () => {
      if (chosenStart !== EMPTY_ROLE) return createPlaceRole(base, { preset: chosenStart, locale });
      const taken = new Set(roles.map((role) => role.label.toLowerCase()));
      const name = t("react.settings.place_role_new_name", "New role");
      let label = name;
      for (let index = 2; taken.has(label.toLowerCase()); index += 1) label = `${name} ${index}`;
      return createPlaceRole(base, { label, description: "", permissions: [] });
    },
    onSuccess: async (role) => {
      await refresh();
      if (role) setOpenKey(role.key);
    },
  });
  const startOptions: DsOption[] = [
    ...presets.map((preset) => ({ value: preset.id, label: presetText(preset.label, locale) || preset.id })),
    { value: EMPTY_ROLE, label: t("react.settings.place_role_start_empty", "Nothing ticked") },
  ];

  return (
    <article className="fs-card" data-testid="place-roles">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{t("react.settings.place_roles", "Roles for places")}</h2>
        <p className="fs-card-description">
          {t(
            "react.settings.place_roles_description",
            "Name a role and tick what it allows. Give it to a person in Edit access, for the whole company or for chosen workspaces, projects and workflows. It never lets anyone manage people, settings or stored secret values.",
          )}
        </p>
      </header>
      <div className="fs-control-grid">
        <span className="fs-footer-actions">
          <span className="min-w-0 flex-1">{t("react.settings.place_role_start_from", "Start a new role from")}</span>
          <DsSelect
            ariaLabel={t("react.settings.place_role_start_from", "Start a new role from")}
            disabled={create.isPending || rolesQuery.isPending}
            onChange={setStartFrom}
            options={startOptions}
            value={chosenStart}
          />
          <Button
            busy={create.isPending}
            busyLabel={t("react.settings.saving", "Saving…")}
            disabled={rolesQuery.isPending || rolesQuery.isError}
            onClick={() => create.mutate()}
            size="sm"
            type="button"
            variant="secondary"
          >
            {t("react.settings.place_role_add", "Add role")}
          </Button>
        </span>
        {create.isError ? (
          <DsAlert title={t("react.settings.place_role_not_saved", "The role was not saved")} tone="danger">
            {create.error instanceof Error ? create.error.message : ""}
          </DsAlert>
        ) : null}
        {rolesQuery.isError ? (
          <p className="fs-field-helper error" role="alert">
            {t("react.settings.place_roles_load_failed", "Roles could not be loaded. Reload the page to try again.")}
          </p>
        ) : null}
        {!rolesQuery.isPending && !rolesQuery.isError && !roles.length ? (
          <p className="fs-field-helper">{t("react.settings.place_roles_none", "This company has no roles of its own yet.")}</p>
        ) : null}
        <DsAccordion
          items={roles.map((role) => ({
            id: role.key,
            header: (
              <span>
                {role.label}
                {" · "}
                {role.holders === 1
                  ? t("react.settings.place_role_holders_one", "1 person")
                  : t("react.settings.place_role_holders", "{count} people", { count: String(role.holders) })}
              </span>
            ),
            panel: (
              <PlaceRoleForm
                base={base}
                key={`${role.key}:${role.label}:${role.permissions.join(",")}`}
                locale={locale}
                onDeleted={() => setOpenKey(null)}
                permissions={permissions}
                presets={presets}
                role={role}
              />
            ),
          }))}
          onOpenChange={setOpenKey}
          openId={openKey}
        />
      </div>
    </article>
  );
}

function PlaceRoleForm({
  base,
  role,
  permissions,
  presets,
  locale,
  onDeleted,
}: Readonly<{
  base: string;
  role: PlaceRole;
  permissions: ReadonlyArray<PlacePermission>;
  presets: ReadonlyArray<PlaceRolePreset>;
  locale: string;
  onDeleted: () => void;
}>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [label, setLabel] = useState(role.label);
  const [description, setDescription] = useState(role.description);
  const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set(role.permissions));
  const [saved, setSaved] = useState(false);
  const groups = useMemo(() => permissionGroups(permissions, t), [permissions, t]);
  const offered = useMemo(() => new Set(groups.flatMap((group) => group.permissions.map((item) => item.key))), [groups]);
  const refresh = () => queryClient.invalidateQueries({ queryKey: projectAccessQueryKeys.all(base) });
  const save = useMutation({
    mutationFn: () => updatePlaceRole(base, role.key, { label: label.trim(), description: description.trim(), permissions: [...ticked].filter((key) => offered.has(key)).sort() }),
    onSuccess: async () => {
      setSaved(true);
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: () => deletePlaceRole(base, role.key),
    onSuccess: async () => {
      onDeleted();
      await refresh();
    },
  });
  const changed = () => { setSaved(false); save.reset(); };
  const toggle = (key: string, checked: boolean) => {
    const next = new Set(ticked);
    if (checked) next.add(key);
    else next.delete(key);
    setTicked(next);
    changed();
  };
  const presetOptions: DsOption[] = presets.map((preset) => ({ value: preset.id, label: presetText(preset.label, locale) || preset.id }));
  const busy = save.isPending || remove.isPending;

  return (
    <div className="fs-control-grid" data-testid={`place-role-${role.key}`}>
      <label className="fs-field">
        <RequiredLabel>{t("react.settings.place_role_name", "Name")}</RequiredLabel>
        <input className="fs-input" disabled={busy} maxLength={80} onChange={(event) => { setLabel(event.target.value); changed(); }} required value={label} />
      </label>
      <label className="fs-field">
        <span className="fs-field-label">{t("react.settings.place_role_description", "What this role is for")}</span>
        <input className="fs-input" disabled={busy} maxLength={500} onChange={(event) => { setDescription(event.target.value); changed(); }} value={description} />
      </label>
      {presetOptions.length ? (
        <span className="fs-footer-actions">
          <span className="min-w-0 flex-1">{t("react.settings.place_role_tick_as", "Tick the boxes of a ready role")}</span>
          <DsSelect
            ariaLabel={t("react.settings.place_role_tick_as_for", "Ready role for {role}", { role: role.label })}
            disabled={busy}
            onChange={(value) => {
              const preset = presets.find((item) => item.id === value);
              if (!preset) return;
              setTicked(new Set(preset.permissions));
              changed();
            }}
            options={presetOptions}
            placeholder={t("react.settings.place_role_choose_preset", "Choose…")}
            value=""
          />
        </span>
      ) : null}
      {groups.map((group) => (
        <fieldset className="fs-field" key={group.area}>
          <legend className="fs-field-label">{group.label}</legend>
          {group.permissions.map((item) => (
            <DsCheckbox checked={ticked.has(item.key)} disabled={busy} key={item.key} onChange={(checked) => toggle(item.key, checked)} value={item.key}>
              {item.label}
            </DsCheckbox>
          ))}
        </fieldset>
      ))}
      {save.isError || remove.isError ? (
        <DsAlert title={t("react.settings.place_role_not_saved", "The role was not saved")} tone="danger">
          {[save.error, remove.error].map((error) => (error instanceof Error ? error.message : "")).filter(Boolean).join(" ")}
        </DsAlert>
      ) : null}
      <span className="fs-footer-actions">
        <Button
          busy={save.isPending}
          busyLabel={t("react.settings.saving", "Saving…")}
          disabled={busy || !label.trim()}
          onClick={() => save.mutate()}
          size="sm"
          type="button"
          variant="secondary"
        >
          {t("react.settings.place_role_save", "Save role")}
        </Button>
        <Button disabled={busy || role.holders > 0} onClick={() => remove.mutate()} size="sm" type="button" variant="ghost-danger">
          {t("react.settings.place_role_delete", "Delete role")}
        </Button>
        {role.holders > 0 ? (
          <span className="fs-field-helper">{t("react.settings.place_role_in_use", "Given to people: change their access before deleting it.")}</span>
        ) : null}
        {saved ? <span className="fs-field-helper" role="status">{t("react.settings.place_role_saved", "Role saved.")}</span> : null}
      </span>
    </div>
  );
}
