import { useQuery } from "@tanstack/react-query";
import { useId, type ReactNode } from "react";

import { DsCheckbox } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { fetchProjectConnectionsList } from "@/pages/projects/connections/api";
import { ConnectionSelect } from "@/pages/workflows/detail/detail-connection-select";
import {
  connectionRowId,
  connectionSelectOption,
  extensionConnectionEligibility,
  extensionConnectionSetupHref,
  operationConnectionTypeIds,
} from "@/pages/workflows/detail/detail-extension-connection";
import {
  textOrEmpty,
  triggerUiFieldPath,
  triggerUiFieldWidget,
} from "@/pages/workflows/detail/detail-helpers";
import type { ProviderTriggerUiField } from "@/pages/workflows/detail/detail-triggers-parts";

type TriggerFieldProps = Readonly<{
  disabled: boolean;
  /** The extension that declares the trigger; its connections fill a connection field. */
  extensionId: string;
  field: ProviderTriggerUiField;
  onChange: (value: unknown) => void;
  projectId: string;
  required: boolean;
  value: unknown;
}>;

/** A trigger field that is one of the project's connections; the saved value is its ID. */
function TriggerConnectionField({ disabled, extensionId, field, onChange, projectId, required, value }: TriggerFieldProps) {
  const { t } = useI18n();
  const noticeId = useId();
  const savedId = firstStringFromUnknownValue([value, ""]);
  const connectionsQuery = useQuery({
    queryKey: ["projects", projectId, "connections"],
    queryFn: () => fetchProjectConnectionsList(projectId),
    enabled: Boolean(projectId),
    retry: false,
    // A connection is often added in another tab just before the form is opened.
    staleTime: 0,
  });
  const requirements = { connectionTypeIds: operationConnectionTypeIds(field), requiredScopes: [] };
  const projectRows = connectionsQuery.data ?? [];
  const rows = projectRows.filter((row) =>
    textOrEmpty(row.extension_id) === extensionId
    && row.enabled !== false
    && (!requirements.connectionTypeIds.length || requirements.connectionTypeIds.includes(textOrEmpty(row.connection_type))));
  const options = rows.map((row) => connectionSelectOption(row, requirements, t));
  const usable = options.filter((option) => !option.disabled);
  const savedRow = rows.find((row) => connectionRowId(row) === savedId);
  const savedGone = Boolean(savedId) && connectionsQuery.isSuccess && !savedRow;
  if (savedId && !savedRow) {
    // Keep the saved choice in sight: by its ID until the list is here, and marked once it is known to be gone.
    const name = textOrEmpty(projectRows.find((row) => connectionRowId(row) === savedId)?.display_name) || savedId;
    options.push({
      value: savedId,
      label: savedGone ? t("react.workflows.trigger_connection_gone_option", "{name} — no longer available", { name }) : name,
    });
  }
  const notices: string[] = [];
  if (connectionsQuery.isError) {
    notices.push(t("react.workflows.trigger_connections_load_failed", "The project's connections could not be loaded. Refresh the list to try again."));
  }
  if (savedGone) {
    notices.push(t("react.workflows.trigger_connection_gone", "The saved connection was removed or turned off. Choose another one."));
  } else if (savedRow) {
    notices.push(extensionConnectionEligibility(savedRow, requirements, t).guidance);
  }
  if (connectionsQuery.isSuccess && !usable.length) {
    notices.push(t("react.workflows.trigger_connection_none", "This project has no connection this trigger can use. Add or repair one on the extension's page, then refresh this list."));
  }
  const notice = notices.filter(Boolean).join(" ");
  return (
    <div>
      <ConnectionSelect
        describedBy={notice ? noticeId : undefined}
        disabled={disabled}
        emptyLabel={required
          ? t("react.workflows.choose_connection", "Choose connection")
          : t("react.workflows.any_connection", "Any connection")}
        help={textOrEmpty(field.help_text)}
        invalid={savedGone}
        label={firstStringFromUnknownValue([field.label, triggerUiFieldPath(field)])}
        onChange={onChange}
        onRefresh={() => ignoreAsyncResult(connectionsQuery.refetch())}
        options={options}
        refreshing={connectionsQuery.isFetching}
        required={required}
        setupHref={extensionConnectionSetupHref(extensionId, projectId)}
        suggestedOption={(savedGone || (required && !savedId)) && usable.length === 1 ? usable[0] : null}
        value={savedId}
      />
      {notice ? <p className="workflow-triggers-help mt-1" data-tone="attention" id={noticeId} role="status">{notice}</p> : null}
    </div>
  );
}

/** One setting an extension declares for its trigger, with the help text it gives. */
export function ProviderTriggerField(props: TriggerFieldProps) {
  const { disabled, field, onChange, required, value } = props;
  const { t } = useI18n();
  const helpId = useId();
  const widget = triggerUiFieldWidget(field);
  if (widget === "project_connection") return <TriggerConnectionField {...props} />;

  const help = textOrEmpty(field.help_text);
  const describedBy = help ? helpId : undefined;
  const label = firstStringFromUnknownValue([field.label, triggerUiFieldPath(field)]);
  const text = firstStringFromUnknownValue([value, ""]);
  const caption = <span>{label}{required ? <span aria-hidden="true" className="fs-required">*</span> : null}</span>;
  let control: ReactNode;
  if (widget === "boolean" || widget === "checkbox") {
    control = <DsCheckbox checked={Boolean(value)} describedBy={describedBy} disabled={disabled} onChange={onChange}>{label}</DsCheckbox>;
  } else if (widget === "select") {
    const options = Array.isArray(field.options) ? field.options : [];
    control = (
      <label className="block text-xs fs-ink-secondary">
        {caption}
        <select aria-describedby={describedBy} className="fs-input mt-1 w-full" disabled={disabled} onChange={(event) => onChange(event.target.value)} value={text}>
          <option value="">{t("react.workflows.select_value", "Select value")}</option>
          {options.map((option) => {
            const optionValue = firstStringFromUnknownValue([option.value, ""]);
            return <option key={optionValue} value={optionValue}>{firstStringFromUnknownValue([option.label, option.value, ""])}</option>;
          })}
        </select>
      </label>
    );
  } else {
    control = (
      <label className="block text-xs fs-ink-secondary">
        {caption}
        <input aria-describedby={describedBy} className="fs-input mt-1 w-full" disabled={disabled} onChange={(event) => onChange(event.target.value)} placeholder={field.placeholder} value={text} />
      </label>
    );
  }
  return (
    <div>
      {control}
      {help ? <p className="fs-field-helper mt-1" id={helpId}>{help}</p> : null}
    </div>
  );
}
