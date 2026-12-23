import type { DsFilterField } from "@/components/shared/design-system-selects";
import { filterRangeParts } from "@/components/shared/filter-range";

/** The values a filter field holds; a `multiple` field keeps a comma list. */
export function filterFieldValues(value: string | undefined): string[] {
  return (value || "").split(",").map((item) => item.trim()).filter(Boolean);
}

/** How an applied typed filter reads in its chip: the text, `a – b`, `≥ a` or `≤ b`. */
function typedFilterLabel(field: DsFilterField, value: string): string {
  if (field.input === "text") return value;
  const [from, to] = filterRangeParts(value);
  if (from && to) return `${from} – ${to}`;
  return from ? `≥ ${from}` : `≤ ${to}`;
}

/** The fields that hold a value, with each value as a person reads it. */
export function appliedFilters(fields: readonly DsFilterField[], values: Readonly<Record<string, string>>): { item: DsFilterField; labels: string[] }[] {
  return fields.flatMap((item) => {
    const value = values[item.key];
    if (!value) return [];
    const chosen = item.multiple ? filterFieldValues(value) : [value];
    const labels = item.input
      ? [typedFilterLabel(item, value)]
      : chosen.map((selected) => item.options.find((option) => option.value === selected)?.label || selected);
    return labels.length ? [{ item, labels }] : [];
  });
}
