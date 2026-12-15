import { useI18n } from "@/lib/i18n/useI18n";
import { useEffect, useId, useRef, useState, type SyntheticEvent } from "react";

import { DsAlert, DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { fetchJson } from "@/lib/http/client";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { conditionHolds, fieldValueEmpty, type ChoiceGridAction, type ChoiceGridFieldValue } from "@/pages/settings/hub/choice-grid";
import { ChoiceGridFieldControl } from "@/pages/settings/hub/choice-grid-fields";

/**
 * A `choice_grid` action that asks for input (ADR 0082): its fields, sent as the
 * POST body to the action's resolved path. A field shown only while another holds
 * a value (`visible_when`) is neither asked nor sent while it is hidden.
 */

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
  const [values, setValues] = useState<Record<string, ChoiceGridFieldValue>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const open = Boolean(action && target);

  useEffect(() => {
    if (!open) {
      setValues({});
      setError("");
      setBusy(false);
      return;
    }
    const defaults: Record<string, ChoiceGridFieldValue> = {};
    for (const field of action?.fields ?? []) {
      if (field.defaultValue !== null) defaults[field.key] = field.defaultValue;
    }
    setValues(defaults);
  }, [open, action]);

  if (!action) return null;

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || busy) return;
    const body: Record<string, ChoiceGridFieldValue> = {};
    for (const field of action.fields) {
      if (!conditionHolds(field.visibleWhen, values)) continue;
      const raw = values[field.key] ?? (field.type === "multi_select" ? [] : "");
      const value = Array.isArray(raw) ? raw : raw.trim();
      if (field.required && fieldValueEmpty(value)) {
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

  const setValue = (key: string, value: ChoiceGridFieldValue) => setValues((current) => ({ ...current, [key]: value }));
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
          if (!conditionHolds(field.visibleWhen, values)) return null;
          const controlId = `${formId}-${field.key}`;
          return (
            <div className="fs-field" key={field.key}>
              <label className={field.required ? "fs-field-label fs-required-label" : "fs-field-label"} htmlFor={controlId}>
                {field.label}
                {field.required ? <span aria-hidden="true" className="fs-required">*</span> : null}
              </label>
              <ChoiceGridFieldControl
                controlId={controlId}
                field={field}
                inputRef={index === 0 ? firstField : undefined}
                onChange={(next) => setValue(field.key, next)}
                value={values[field.key]}
              />
            </div>
          );
        })}
        {error ? <DsAlert title={error} tone="danger" /> : null}
      </form>
    </DsDialog>
  );
}
