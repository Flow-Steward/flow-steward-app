import type { ReactNode } from "react";

import { DsAlert, OptionalLabel, RequiredLabel } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { useStableRowKeys } from "@/lib/utils/stable-row-keys";
import { textOrEmpty } from "@/pages/workflows/detail/detail-helpers";
import { hasValue } from "@/pages/workflows/detail/detail-step-value";
import { TabularJsonField } from "@/pages/workflows/detail/detail-tabular-json-field";

type VariableInput = (options: {
  ariaLabel: string;
  className: string;
  onChange: (value: string) => void;
  panelId: string;
  placeholder: string;
  value: string;
}) => ReactNode;

type Props = Readonly<{
  hint?: string;
  inputClass: string;
  label: string;
  onChange: (value: unknown) => void;
  onValidationChange?: (name: string, error: string) => void;
  panelId: string;
  placeholder: string;
  renderVariable: VariableInput;
  required?: boolean;
  value: unknown;
}>;

/**
 * A setting that names one variable, or holds a list or an object written in the workflow.
 * It is shown as what it is, and an edit changes only the entry that was edited.
 */
export function StepValueField(props: Props) {
  const { hint, inputClass, label, onChange, onValidationChange, panelId, placeholder, renderVariable, required, value } = props;
  const Label = required ? RequiredLabel : OptionalLabel;
  const note = hint ? <span className="mt-1 block text-[11px] text-[var(--fs-text-tertiary)]">{hint}</span> : null;
  if (Array.isArray(value)) return <ListValue {...props} items={value} note={note} />;
  if (value !== null && typeof value === "object") {
    return (
      <div className="text-xs text-[var(--fs-text-secondary)]">
        <TabularJsonField className={`${inputClass} min-h-20 font-mono text-[11px]`} label={label} name={panelId} onChange={onChange} onValidationChange={onValidationChange} shape="object" value={value} />
        {note}
      </div>
    );
  }
  return (
    <label className="block text-xs text-[var(--fs-text-secondary)]">
      <Label>{label}</Label>
      {renderVariable({ ariaLabel: label, className: inputClass, onChange, panelId, placeholder, value: textOrEmpty(value) })}
      {note}
    </label>
  );
}

function ListValue({ inputClass, items, label, note, onChange, onValidationChange, panelId, placeholder, renderVariable, required }: Props & Readonly<{ items: unknown[]; note: ReactNode }>) {
  const { t } = useI18n();
  const rows = useStableRowKeys(items.length, panelId);
  const Label = required ? RequiredLabel : OptionalLabel;
  const change = (at: number, next: unknown) => onChange(items.map((item, index) => (index === at ? next : item)));
  const remove = (at: number) => {
    rows.remove(at);
    onChange(items.filter((_, index) => index !== at));
  };
  return (
    <div aria-label={label} className="space-y-2 text-xs text-[var(--fs-text-secondary)]" role="group">
      <Label>{label}</Label>
      {items.map((item, at) => {
        const name = t("react.workflows.knowledge_list_entry", "{label}, entry {number}", { label, number: at + 1 });
        return (
          <div className="flex items-start gap-2" key={rows.keys[at]}>
            <div className="min-w-0 flex-1">
              {typeof item === "string"
                ? renderVariable({ ariaLabel: name, className: inputClass, onChange: (next) => change(at, next), panelId: `${panelId}-${at}`, placeholder, value: item })
                : <TabularJsonField className={`${inputClass} min-h-16 font-mono text-[11px]`} label={name} name={`${panelId}-${rows.keys[at]}`} onChange={(next) => change(at, next)} onValidationChange={onValidationChange} shape="value" value={item} />}
            </div>
            <Button aria-label={t("react.workflows.knowledge_list_remove", "Remove {name}", { name })} onClick={() => remove(at)} type="button" variant="secondary">
              {t("extensions.repeater.remove", "Remove")}
            </Button>
          </div>
        );
      })}
      {required && !hasValue(items) ? <DsAlert title={t("react.workflows.knowledge_list_empty", "This list is empty. Add an entry, or choose one variable that holds all of them.")} tone="warning" /> : null}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => onChange([...items, ""])} type="button" variant="secondary">{t("react.workflows.knowledge_list_add", "Add an entry")}</Button>
        {items.length ? null : <Button onClick={() => onChange("")} type="button" variant="secondary">{t("react.workflows.knowledge_list_variable", "Choose one variable")}</Button>}
      </div>
      {note}
    </div>
  );
}
