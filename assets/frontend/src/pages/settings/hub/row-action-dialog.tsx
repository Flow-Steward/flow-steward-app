import { useI18n } from "@/lib/i18n/useI18n";
import { useEffect, useId, useRef, useState, type SyntheticEvent } from "react";

import { DsAlert, DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { fetchJson } from "@/lib/http/client";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { OneTimeTokenSecret } from "@/pages/settings/shared/one-time-token-secret";
import { type RowAction, rowActionResultLink } from "@/pages/settings/hub/resource-admin-surface";

/**
 * The dialog of a row action that asks for input (ADR 0082): its fields, sent as
 * the POST body to the row's path. When the action names a result link, the dialog
 * then shows that link once with a Copy button instead of closing.
 */
export function RowActionDialog({
  action,
  onClose,
  onDone,
  recordName,
  target,
}: Readonly<{
  action: RowAction | null;
  onClose: () => void;
  /** Called after a successful request; `message` is set when the dialog closed. */
  onDone: (message: string) => void;
  recordName: string;
  /** The row's resolved path, or empty when the dialog is closed. */
  target: string;
}>) {
  const { t } = useI18n();
  const formId = useId();
  const firstField = useRef<HTMLInputElement>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState("");
  const open = Boolean(action && target);

  useEffect(() => {
    if (!open) {
      setValues({});
      setError("");
      setLink("");
      setBusy(false);
    }
  }, [open]);

  if (!action) return null;

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || busy || link) return;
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
      const payload = await fetchJson<Record<string, unknown>>(target, { method: "POST", body: JSON.stringify(body) });
      const resultLink = rowActionResultLink(action, payload, globalThis.location.origin);
      if (resultLink) {
        setLink(resultLink);
        onDone("");
      } else {
        onDone(action.successText || t("react.settings.row_action_done", "Done."));
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("react.settings.row_action_failed", "The action failed."));
    } finally {
      setBusy(false);
    }
  }

  const title = action.dialogTitle || action.label;
  return (
    <DsDialog
      busy={busy}
      closeLabel={t("common.close", "Close")}
      description={recordName}
      eyebrow={t("shell.nav.settings", "Settings")}
      footer={
        link ? (
          <button className="fs-button primary" onClick={onClose} type="button">
            {t("common.close", "Close")}
          </button>
        ) : (
          <>
            <button className="fs-button" disabled={busy} onClick={onClose} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button busy={busy} form={formId} type="submit" variant="primary">
              {action.submitLabel || action.label}
            </Button>
          </>
        )
      }
      initialFocusRef={firstField}
      onClose={onClose}
      open={open}
      title={title}
    >
      {link ? (
        <OneTimeTokenSecret
          copiedMessage={t("react.settings.row_action_link_copied", "Link copied.")}
          copyLabel={t("react.settings.row_action_copy_link", "Copy link")}
          label={title}
          notice={action.resultLinkText || t("react.settings.row_action_link_shown_once", "Copy this link and send it. It is shown only now and works once.")}
          secret={link}
          title={t("react.settings.row_action_link", "Link")}
        />
      ) : (
        <form className="fs-panel-group" id={formId} noValidate onSubmit={(event) => ignoreAsyncResult(submit(event))}>
          {action.fields.map((field, index) => {
            const controlId = `${formId}-${field.key}`;
            return (
              <div className="fs-field" key={field.key}>
                <label className={field.required ? "fs-field-label fs-required-label" : "fs-field-label"} htmlFor={controlId}>
                  {field.label}
                  {field.required ? <span aria-hidden="true" className="fs-required">*</span> : null}
                </label>
                <input
                  aria-describedby={field.help ? `${controlId}-help` : undefined}
                  autoComplete={field.type === "email" ? "off" : undefined}
                  className="fs-input"
                  id={controlId}
                  name={field.key}
                  onChange={(event) => {
                    const next = event.target.value;
                    setValues((current) => ({ ...current, [field.key]: next }));
                  }}
                  placeholder={field.placeholder}
                  ref={index === 0 ? firstField : undefined}
                  required={field.required}
                  type={field.type}
                  value={values[field.key] ?? ""}
                />
                {field.help ? <span className="fs-field-helper" id={`${controlId}-help`}>{field.help}</span> : null}
              </div>
            );
          })}
          {error ? <DsAlert title={error} tone="danger" /> : null}
        </form>
      )}
    </DsDialog>
  );
}
