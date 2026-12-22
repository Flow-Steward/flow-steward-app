import type { QueryExplanation } from "@/pages/registry/datasets/api";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";

/** What the figures of a query mean, in the order an administrator reads it. */
function explanationFields(
  t: I18nContextValue["t"] = fallbackContext.t,
): Array<{ key: keyof QueryExplanation; label: string; placeholder: string }> {
  return [
    { key: "measure", label: t("react.registry.query_measure", "What it counts"), placeholder: t("react.registry.query_measure_example", "e.g. Every tourist once per arrival") },
    { key: "period", label: t("react.registry.query_period", "Period"), placeholder: t("react.registry.query_period_example", "e.g. 30 days from the chosen date") },
    { key: "time_zone", label: t("react.registry.query_time_zone", "Time zone"), placeholder: "Europe/Vilnius" },
    { key: "exclusions", label: t("react.registry.query_exclusions", "What is left out"), placeholder: t("react.registry.query_exclusions_example", "e.g. Cancelled bookings") },
    { key: "system", label: t("react.registry.query_system", "Where the figures come from"), placeholder: t("react.registry.query_system_example", "e.g. Booking system") },
    { key: "control_figure", label: t("react.registry.query_control_figure", "Known correct figure"), placeholder: t("react.registry.query_control_figure_example", "e.g. 214 arrivals in May") },
  ];
}

export function QueryExplanationFields({
  onChange,
  readOnly,
  value,
}: Readonly<{ onChange: (value: QueryExplanation) => void; readOnly: boolean; value: QueryExplanation }>) {
  const { t } = useI18n();
  return (
    <>
      {explanationFields(t).map((field) => (
        <div className="fs-field" key={field.key}>
          <label className="fs-field-label" htmlFor={`saved-query-${field.key}`}>{field.label}</label>
          <input
            className="fs-input"
            id={`saved-query-${field.key}`}
            onChange={(event) => onChange({ ...value, [field.key]: event.target.value })}
            placeholder={field.placeholder}
            readOnly={readOnly}
            value={value[field.key] || ""}
          />
        </div>
      ))}
    </>
  );
}

export function QueryExplanationList({ value }: Readonly<{ value: QueryExplanation }>) {
  const { t } = useI18n();
  return (
    <dl className="grid gap-3 sm:grid-cols-2">
      {explanationFields(t).map((field) => (
        <div key={field.key}>
          <dt className="fs-field-label">{field.label}</dt>
          <dd className="break-words">{value[field.key] || t("react.registry.query_not_described", "Not described")}</dd>
        </div>
      ))}
    </dl>
  );
}
