import { useI18n } from "@/lib/i18n/useI18n";
import { useEffect, useId, useRef, useState, type Dispatch, type ReactNode, type SetStateAction, type SyntheticEvent } from "react";

import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Info } from "lucide-react";

import {
  DsCheckbox,
  DsSelect,
  MultiCombobox,
  SensitiveInput,
  SingleCombobox,
} from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { ViewportTooltip } from "@/components/ui/viewport-tooltip";
import { fetchJson } from "@/lib/http/client";
import { choiceOptionsFromPayload, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import {
  type ControlSurfaceField,
  type FormResource,
  type FormValue,
  type FormValues,
  type OptionsByPath,
  fieldControlId,
  fieldOptions,
  fixedOption,
  resourceSaveLabel,
  visibleFormFields,
} from "@/pages/settings/hub/resource-admin-fields";
import type { RowAction } from "@/pages/settings/hub/resource-admin-surface";

/** The host-rendered form of a settings record; its field rules live in resource-admin-fields. */

/**
 * A field's help as a small info icon beside its label. The icon takes focus (a
 * button that does nothing when pressed), so a screen reader reads its name, then
 * the help; hover and keyboard focus show the help as a tooltip, and Escape or
 * leaving hides it. The control itself stays described by the same text.
 */
function FieldHelpHint({ fieldLabel, help }: Readonly<{ fieldLabel: string; help: string }>) {
  const { t } = useI18n();
  const tooltipId = useId();
  const icon = useRef<HTMLButtonElement>(null);
  const [focused, setFocused] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const shown = (focused || hovered) && !dismissed;
  return (
    <>
      <button
        aria-describedby={shown ? tooltipId : undefined}
        aria-label={t("react.settings.field_help", "About {field}", { field: fieldLabel })}
        className="fs-field-hint"
        onBlur={() => {
          setFocused(false);
          setDismissed(false);
        }}
        onFocus={() => setFocused(true)}
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !shown) return;
          event.stopPropagation();
          setDismissed(true);
        }}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => {
          setHovered(false);
          setDismissed(false);
        }}
        ref={icon}
        type="button"
      >
        <Info aria-hidden="true" />
      </button>
      {shown ? <ViewportTooltip anchor={icon} id={tooltipId}>{help}</ViewportTooltip> : null}
    </>
  );
}

function SearchableReference({
  controlId,
  field,
  setFieldValue,
  value,
}: Readonly<{
  controlId: string;
  field: ControlSurfaceField;
  setFieldValue: (value: string) => void;
  value: string;
}>) {
  const { t } = useI18n();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<ChoiceOption>();
  useEffect(() => {
    const timer = globalThis.setTimeout(() => setQuery(search), 200);
    return () => globalThis.clearTimeout(timer);
  }, [search]);
  const result = useQuery({
    queryKey: ["resource-reference", field.optionsPath, query],
    queryFn: async ({ signal }) => {
      const url = new URL(field.optionsPath, globalThis.location.origin);
      url.searchParams.set("q", query);
      return choiceOptionsFromPayload(await fetchJson(`${url.pathname}${url.search}`, { signal }));
    },
    retry: false,
  });
  const matches = search === query ? result.data ?? [] : [];
  const options = selected && selected.value === value && !matches.some((option) => option.value === value)
    ? [selected, ...matches]
    : matches;
  return (
    <>
      <SingleCombobox
        ariaLabel={field.label}
        id={controlId}
        loading={search !== query || result.isFetching}
        loadingLabel={t("react.settings.searching_options", "Searching…")}
        onChange={(next) => {
          setSelected(options.find((option) => option.value === next));
          setFieldValue(next);
        }}
        onSearchChange={(next) => setSearch(next.trim().slice(0, 120))}
        options={options}
        placeholder={field.placeholder || t("react.shared.search_options", "Search options")}
        value={value}
      />
      {search === query && result.isError ? (
        <span className="fs-field-helper error" role="alert">
          {t("react.settings.reference_search_failed", "Options could not be loaded. Change your search to try again.")}
        </span>
      ) : null}
    </>
  );
}

export function ResourceFieldControl({
  controlId,
  editingId,
  field,
  options,
  setFieldValue,
  value,
}: Readonly<{
  controlId: string;
  editingId: string;
  field: ControlSurfaceField;
  options: ChoiceOption[];
  setFieldValue: (value: FormValue) => void;
  value: FormValue;
}>) {
  const { t } = useI18n();
  // Untrimmed: trimming while typing would swallow every space between words.
  const textValue = typeof value === "string" ? value : "";
  if (field.type === "select") {
    return (
      <DsSelect
        ariaLabel={field.label}
        describedBy={field.help ? `${controlId}-help` : undefined}
        id={controlId}
        onChange={setFieldValue}
        options={options}
        required={field.required}
        value={textValue}
      />
    );
  }
  if (field.type === "reference") {
    if (field.searchOptions) {
      return <SearchableReference controlId={controlId} field={field} setFieldValue={setFieldValue} value={textValue} />;
    }
    return (
      <SingleCombobox
        ariaLabel={field.label}
        id={controlId}
        onChange={setFieldValue}
        options={options}
        placeholder={field.placeholder || t("react.settings.choose_option", "Choose…")}
        value={textValue}
      />
    );
  }
  if (field.type === "multi_choice") {
    return (
      <MultiCombobox
        ariaLabel={field.label}
        onChange={setFieldValue}
        options={options}
        placeholder={field.placeholder || t("react.settings.choose_options", "Choose one or more…")}
        required={field.required}
        selected={Array.isArray(value) ? value : []}
      />
    );
  }
  if (field.type === "secret") {
    return (
      <SensitiveInput
        ariaLabel={field.label}
        autoComplete="new-password"
        className="fs-input"
        id={controlId}
        name={field.key}
        onChange={(event) => setFieldValue(event.target.value)}
        placeholder={
          field.placeholder ||
          (editingId ? t("react.settings.secret_keep_blank", "Leave blank to keep the saved value") : "")
        }
        required={field.required && !editingId}
        value={textValue}
      />
    );
  }
  if (field.type === "textarea" || field.type === "json") {
    return (
      <textarea
        aria-describedby={field.help ? `${controlId}-help` : undefined}
        className={field.type === "json" ? "fs-textarea fs-code-value" : "fs-textarea"}
        id={controlId}
        name={field.key}
        onChange={(event) => setFieldValue(event.target.value)}
        placeholder={field.placeholder}
        required={field.required && !editingId}
        value={textValue}
      />
    );
  }
  return (
    <input
      aria-describedby={field.help ? `${controlId}-help` : undefined}
      className="fs-input"
      id={controlId}
      name={field.key}
      onChange={(event) => setFieldValue(event.target.value)}
      placeholder={field.placeholder}
      required={field.required}
      type={field.type === "number" ? "number" : "text"}
      value={textValue}
    />
  );
}

export function ResourceFormField({
  editingId,
  field,
  formValues,
  optionsByPath,
  resource,
  setFormValues,
  trailing,
}: Readonly<{
  editingId: string;
  field: ControlSurfaceField;
  formValues: FormValues;
  optionsByPath: OptionsByPath;
  resource: FormResource;
  setFormValues: Dispatch<SetStateAction<FormValues>>;
  /** Controls shown on the checkbox's line after its hint (record actions). */
  trailing?: ReactNode;
}>) {
  const { t } = useI18n();
  const controlId = fieldControlId(resource, field, editingId);
  const helpId = `${controlId}-help`;
  const setFieldValue = (value: FormValue) => setFormValues((current) => ({ ...current, [field.key]: value }));
  // The help is a hint beside the label; the control stays described by the text.
  const hint = field.help ? <FieldHelpHint fieldLabel={field.label} help={field.help} /> : null;
  const help = field.help ? <span className="sr-only" id={helpId}>{field.help}</span> : null;
  if (field.type === "checkbox") {
    // The checkbox carries its own label, the published control anatomy.
    return (
      <div className="fs-field fs-field-checkbox">
        <div className="fs-field-label-row checkbox">
          <DsCheckbox checked={Boolean(formValues[field.key])} describedBy={field.help ? helpId : undefined} name={field.key} onChange={setFieldValue}>
            {field.label}
          </DsCheckbox>
          {hint}
          {trailing ? <span className="fs-field-trailing">{trailing}</span> : null}
        </div>
        {help}
      </div>
    );
  }
  const fixed = fixedOption(field, optionsByPath);
  const label = (
    <label className={field.required && !fixed ? "fs-field-label fs-required-label" : "fs-field-label"} htmlFor={controlId}>
      {field.label}
      {field.required && !fixed ? <span aria-hidden="true" className="fs-required">*</span> : null}
    </label>
  );
  return (
    <div className="fs-field">
      {hint ? <div className="fs-field-label-row">{label}{hint}</div> : label}
      {fixed ? (
        // One allowed value: nothing to choose, so it is shown, not offered.
        <input
          aria-describedby={field.help ? helpId : undefined}
          className="fs-input"
          id={controlId}
          name={field.key}
          readOnly
          value={fixed.label}
        />
      ) : (
        <ResourceFieldControl
          controlId={controlId}
          editingId={editingId}
          field={field}
          options={fieldOptions(field, optionsByPath)}
          setFieldValue={setFieldValue}
          value={formValues[field.key]}
        />
      )}
      {!field.required && field.type === "reference" && formValues[field.key] ? (
        <button className="fs-link self-start" onClick={() => setFieldValue("")} type="button">
          {t("common.clear", "Clear")}
        </button>
      ) : null}
      {help}
    </div>
  );
}

export function ResourceForm({
  actions = [],
  blockedMessage,
  editingId,
  formValues,
  onAction,
  onCancel,
  onSubmit,
  optionsByPath,
  resource,
  saving,
  setFormValues,
}: Readonly<{
  /** Declared actions of the record being edited (placement edit_form). */
  actions?: RowAction[];
  blockedMessage?: string;
  editingId: string;
  formValues: FormValues;
  onAction?: (action: RowAction) => void;
  onCancel: () => void;
  onSubmit: (event: SyntheticEvent<HTMLFormElement>) => void;
  optionsByPath: OptionsByPath;
  resource: FormResource;
  saving: boolean;
  setFormValues: Dispatch<SetStateAction<FormValues>>;
}>) {
  const { t } = useI18n();
  const visibleFields = visibleFormFields(resource, formValues, editingId, optionsByPath);
  const actionButtons = editingId && actions.length
    ? actions.map((action) => (
        // Not submit buttons: an action leaves the form's unsaved values as they are.
        <button className="fs-button" disabled={saving} key={action.key} onClick={() => onAction?.(action)} type="button">
          {action.label}
        </button>
      ))
    : null;
  const lastBasicField = visibleFields.filter((field) => !field.advanced).at(-1);
  // After a last checkbox the actions share its line; otherwise they end the fields' row.
  const actionsOnCheckbox = Boolean(actionButtons) && lastBasicField?.type === "checkbox";
  const renderField = (field: ControlSurfaceField) => (
    <ResourceFormField
      trailing={actionsOnCheckbox && field === lastBasicField ? actionButtons : undefined}
      editingId={editingId}
      field={field}
      formValues={formValues}
      key={field.key}
      optionsByPath={optionsByPath}
      resource={resource}
      setFormValues={setFormValues}
    />
  );
  const basicFields = visibleFields.filter((field) => !field.advanced);
  const advancedFields = visibleFields.filter((field) => field.advanced);
  return (
    <form
      className="fs-surface-radius fs-surface-inset border border-subtle fs-panel-group p-4"
      noValidate
      onSubmit={onSubmit}
    >
      <div className="fs-form-row-with-actions">
        <div className="fs-form-grid">{basicFields.map(renderField)}</div>
        {actionButtons && !actionsOnCheckbox ? <div className="fs-form-inline-actions">{actionButtons}</div> : null}
      </div>
      {advancedFields.length ? (
        <details className="fs-disclosure">
          <summary>
            <ChevronRight aria-hidden="true" className="fs-disclosure-chevron" />
            {t("react.settings.advanced_settings", "Advanced settings")}
          </summary>
          <div className="fs-disclosure-body fs-form-grid">{advancedFields.map(renderField)}</div>
        </details>
      ) : null}
      {blockedMessage ? <p className="fs-field-helper" role="status">{blockedMessage}</p> : null}
      <div className="fs-footer-actions">
        <Button busy={saving} busyLabel={t("react.settings.saving", "Saving…")} disabled={Boolean(blockedMessage)} type="submit" variant="primary">
          {resourceSaveLabel(Boolean(editingId), t)}
        </Button>
        <button className="fs-button" onClick={onCancel} type="button">
          {t("common.cancel", "Cancel")} </button>
      </div>
    </form>
  );
}
