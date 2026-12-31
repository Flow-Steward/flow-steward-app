import { RefreshCw } from "lucide-react";
import { useId } from "react";

import { DsSelect, RequiredLabel } from "@/components/shared/design-system";
import { IconButton } from "@/components/ui/icon-button";
import { useI18n } from "@/lib/i18n/useI18n";
import type { SelectOption } from "@/pages/workflows/detail/detail-helpers";

/** The select's last option: opens the extension's setup page instead of choosing. */
const ADD_CONNECTION_OPTION = "__add_connection__";

/**
 * The project connection picker of an extension: pick a connection by name, or
 * add one in the extension (new tab) and refresh here. Action steps and
 * provider triggers share it.
 */
export function ConnectionSelect({
  describedBy,
  disabled = false,
  emptyLabel,
  help,
  invalid = false,
  label,
  onChange,
  onRefresh,
  options,
  refreshing = false,
  required = false,
  setupHref = "",
  suggestedOption = null,
  value,
}: Readonly<{
  /** Id of a further message shown by the caller, announced after the help. */
  describedBy?: string;
  disabled?: boolean;
  /** What leaving the choice empty means. */
  emptyLabel: string;
  help?: string;
  invalid?: boolean;
  label: string;
  onChange: (connectionId: string) => void;
  onRefresh: () => void;
  options: SelectOption[];
  refreshing?: boolean;
  required?: boolean;
  setupHref?: string;
  /** The only connection there is to choose, offered as one click. */
  suggestedOption?: { label: string; value: string } | null;
  value: string;
}>) {
  const { t } = useI18n();
  const helpId = useId();
  return (
    <div className="block text-xs text-[var(--fs-text-secondary)]">
      {required ? <RequiredLabel>{label}</RequiredLabel> : <span>{label}</span>}
      <div className="mt-1 flex items-center gap-2">
        <DsSelect
          ariaLabel={label}
          className="fs-select-constrained min-w-0 flex-1"
          describedBy={[help ? helpId : "", describedBy].filter(Boolean).join(" ") || undefined}
          disabled={disabled}
          invalid={invalid}
          onChange={(nextValue) => {
            if (nextValue === ADD_CONNECTION_OPTION) {
              window.open(setupHref, "_blank", "noopener,noreferrer");
              return;
            }
            onChange(nextValue);
          }}
          options={[
            { value: "", label: emptyLabel },
            ...options.map((option) => ({ value: option.value, label: option.label, disabled: option.disabled })),
            ...(setupHref ? [{ value: ADD_CONNECTION_OPTION, label: t("react.workflows.add_new_connection", "Add new connection…") }] : []),
          ]}
          required={required}
          value={value}
        />
        <IconButton
          aria-busy={refreshing}
          disabled={disabled}
          icon={RefreshCw}
          label={t("react.workflows.refresh_connections", "Refresh connections")}
          onClick={onRefresh}
        />
      </div>
      {help ? <p className="fs-field-helper mt-1" id={helpId}>{help}</p> : null}
      {suggestedOption ? (
        <button
          className="fs-button sm secondary mt-2"
          disabled={disabled}
          onClick={() => onChange(suggestedOption.value)}
          type="button"
        >
          {t("react.workflows.use", "Use")}{" "}{suggestedOption.label}
        </button>
      ) : null}
    </div>
  );
}
