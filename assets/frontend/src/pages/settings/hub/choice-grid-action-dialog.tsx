import { useI18n } from "@/lib/i18n/useI18n";
import { useEffect, useId, useRef, useState, type SyntheticEvent } from "react";

import { useQuery } from "@tanstack/react-query";

import { DsAlert, DsDialog, DsSelect, SingleCombobox } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { fetchJson } from "@/lib/http/client";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { choiceOptionsFromPayload, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import type { ChoiceGridAction, ChoiceGridField } from "@/pages/settings/hub/choice-grid";

/**
 * A `choice_grid` action that asks for input (ADR 0082): its text, select and
 * reference fields, sent as the POST body to the action's resolved path. A
 * reference loads its choices from the module (`options_path`, `?q=` while the
 * person types when it is searchable).
 */

function ReferenceField({
  controlId,
  field,
  onChange,
  value,
}: Readonly<{
  controlId: string;
  field: ChoiceGridField;
  onChange: (value: string) => void;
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
  const effectiveQuery = field.search ? query : "";
  const result = useQuery({
    queryKey: ["choice-grid-reference", field.optionsPath, effectiveQuery],
    queryFn: async ({ signal }) => {
      const path = field.search ? `${field.optionsPath}?q=${encodeURIComponent(effectiveQuery)}` : field.optionsPath;
      return choiceOptionsFromPayload(await fetchJson(path, { signal }));
    },
    retry: false,
  });
  const settled = !field.search || search === query;
  const matches = settled ? result.data ?? [] : [];
  const options = selected && selected.value === value && !matches.some((option) => option.value === value) ? [selected, ...matches] : matches;
  return (
    <>
      <SingleCombobox
        ariaLabel={field.label}
        id={controlId}
        loading={!settled || result.isFetching}
        loadingLabel={t("react.settings.searching_options", "Searching…")}
        onChange={(next) => {
          setSelected(options.find((option) => option.value === next));
          onChange(next);
        }}
        onSearchChange={field.search ? (next) => setSearch(next.trim().slice(0, 120)) : undefined}
        options={options}
        placeholder={t("react.settings.choose_option", "Choose…")}
        value={value}
      />
      {settled && result.isError ? (
        <span className="fs-field-helper error" role="alert">
          {t("react.settings.reference_search_failed", "Options could not be loaded. Change your search to try again.")}
        </span>
      ) : null}
    </>
  );
}

export function ChoiceGridActionDialog({
  action,
  onClose,
  onDone,
  subject,
  target,
}: Readonly<{
  action: ChoiceGridAction | null;
  onClose: () => void;
  /** Called with the module's answer after a successful request. */
  onDone: (payload: unknown) => void;
  /** What the action acts on (a column, row or item), shown under the title. */
  subject: string;
  target: string;
}>) {
  const { t } = useI18n();
  const formId = useId();
  const firstField = useRef<HTMLInputElement>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const open = Boolean(action && target);

  useEffect(() => {
    if (!open) {
      setValues({});
      setError("");
      setBusy(false);
    }
  }, [open]);

  if (!action) return null;

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || busy) return;
    const body: Record<string, string> = {};
    for (const field of action.fields) {
      const value = (values[field.key] ?? "").trim();
      if (field.required && !value) {
        setError(t("react.settings.row_action_field_required", "Fill in {field}.", { field: field.label }));
        return;
      }
      body[field.key] = value;
    }
    setError("");
    setBusy(true);
    try {
      const payload = await fetchJson<unknown>(target, { method: "POST", body: JSON.stringify(body) });
      onDone(payload);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("react.settings.row_action_failed", "The action failed."));
    } finally {
      setBusy(false);
    }
  }

  const setValue = (key: string, value: string) => setValues((current) => ({ ...current, [key]: value }));
  return (
    <DsDialog
      busy={busy}
      closeLabel={t("common.close", "Close")}
      description={subject}
      eyebrow={t("shell.nav.settings", "Settings")}
      footer={
        <>
          <button className="fs-button" disabled={busy} onClick={onClose} type="button">
            {t("common.cancel", "Cancel")}
          </button>
          <Button busy={busy} form={formId} type="submit" variant="primary">
            {action.label}
          </Button>
        </>
      }
      initialFocusRef={firstField}
      onClose={onClose}
      open={open}
      title={action.label}
    >
      <form className="fs-panel-group" id={formId} noValidate onSubmit={(event) => ignoreAsyncResult(submit(event))}>
        {action.fields.map((field, index) => {
          const controlId = `${formId}-${field.key}`;
          const value = values[field.key] ?? "";
          let control;
          if (field.type === "reference") {
            control = <ReferenceField controlId={controlId} field={field} onChange={(next) => setValue(field.key, next)} value={value} />;
          } else if (field.type === "select") {
            control = <DsSelect ariaLabel={field.label} id={controlId} onChange={(next) => setValue(field.key, next)} options={field.options} required={field.required} value={value} />;
          } else {
            control = (
              <input
                className="fs-input"
                id={controlId}
                name={field.key}
                onChange={(event) => setValue(field.key, event.target.value)}
                ref={index === 0 ? firstField : undefined}
                required={field.required}
                type="text"
                value={value}
              />
            );
          }
          return (
            <div className="fs-field" key={field.key}>
              <label className={field.required ? "fs-field-label fs-required-label" : "fs-field-label"} htmlFor={controlId}>
                {field.label}
                {field.required ? <span aria-hidden="true" className="fs-required">*</span> : null}
              </label>
              {control}
            </div>
          );
        })}
        {error ? <DsAlert title={error} tone="danger" /> : null}
      </form>
    </DsDialog>
  );
}
