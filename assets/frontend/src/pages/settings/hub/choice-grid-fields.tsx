import { useI18n } from "@/lib/i18n/useI18n";
import { useEffect, useState, type Ref } from "react";

import { useQuery } from "@tanstack/react-query";

import { DsCheckbox, DsRadio, DsSelect, MultiCombobox, SingleCombobox } from "@/components/shared/design-system";
import { fetchJson } from "@/lib/http/client";
import { choiceOptionsFromPayload, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import type { ChoiceGridField, ChoiceGridFieldValue } from "@/pages/settings/hub/choice-grid";

/**
 * One `choice_grid` field (ADR 0082): text, a single choice (`select`, or `radio`
 * buttons), several choices (`multi_select`) or a `reference` whose choices the
 * module loads from `options_path` (`?q=` while the person types when it is
 * searchable). Used by action dialogs and by the fields a grid's answer shows.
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

export function ChoiceGridFieldControl({
  controlId,
  disabled = false,
  field,
  inputRef,
  onChange,
  value,
}: Readonly<{
  controlId: string;
  disabled?: boolean;
  field: ChoiceGridField;
  inputRef?: Ref<HTMLInputElement>;
  onChange: (value: ChoiceGridFieldValue) => void;
  value: ChoiceGridFieldValue | undefined;
}>) {
  const { t } = useI18n();
  const single = Array.isArray(value) ? "" : value ?? "";
  if (field.type === "reference") {
    return <ReferenceField controlId={controlId} field={field} onChange={onChange} value={single} />;
  }
  if (field.type === "check") {
    return (
      <DsCheckbox checked={single === "true"} disabled={disabled} name={field.key} onChange={(checked) => onChange(checked ? "true" : "false")}>
        {field.label}
      </DsCheckbox>
    );
  }
  if (field.type === "select") {
    return <DsSelect ariaLabel={field.label} disabled={disabled} id={controlId} onChange={onChange} options={field.options} required={field.required} value={single} />;
  }
  if (field.type === "radio") {
    return (
      <div aria-label={field.label} className="fs-choice-grid-radios" id={controlId} role="radiogroup">
        {field.options.map((option) => (
          <DsRadio checked={single === option.value} disabled={disabled} key={option.value} name={controlId} onChange={() => onChange(option.value)} value={option.value}>
            {option.label}
          </DsRadio>
        ))}
      </div>
    );
  }
  if (field.type === "multi_select") {
    return (
      <MultiCombobox
        ariaLabel={field.label}
        disabled={disabled}
        onChange={onChange}
        options={field.options}
        placeholder={t("react.settings.choose_option", "Choose…")}
        required={field.required}
        selected={Array.isArray(value) ? value : []}
      />
    );
  }
  return (
    <input
      className="fs-input"
      disabled={disabled}
      id={controlId}
      name={field.key}
      onChange={(event) => onChange(event.target.value)}
      ref={inputRef}
      required={field.required}
      type="text"
      value={single}
    />
  );
}
