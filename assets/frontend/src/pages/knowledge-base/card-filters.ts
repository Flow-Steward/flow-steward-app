import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { DsFilterField } from "@/components/shared/design-system";
import type { I18nContextValue } from "@/lib/i18n/context";
import { fetchTags, type CardType, type CountedLabel, type KnowledgeBaseDetail, type Person, type Taxonomy } from "@/pages/knowledge-base/api";
import { describedTypes } from "@/pages/knowledge-base/standard-model";
import { operatorFilterFields, operatorFilterKey } from "@/pages/operator/section-filters";
import type { OperatorFilterView } from "@/pages/operator/types";

type Translate = I18nContextValue["t"];
export type FilterValues = Record<string, string>;

/** What the list without a type can be filtered by. */
export const GENERAL_FILTERS = ["review", "category", "tag"];
/** Where a search can look; a type adds the filters of its list. */
const SEARCH_FILTERS = ["category", "tag"];

// A field with several values keeps them in one string with commas between them.
const inList = (values: string[]) => values.map((value) => ({ value: encodeURIComponent(value), label: value }));

/** Trees people work with: the empty built-in one is left out. */
export const usedTrees = (groups: readonly Taxonomy[] = []) => groups.filter((group) => group.name || group.terms.length || group.type_ids.length);

/** The taxonomies a card of this type is filed under, one field each. */
export function categoryTrees(base: KnowledgeBaseDetail, typeId: string): { id: string; name: string; options: { value: string; label: string }[] }[] {
  const groups = base.taxonomy?.groups;
  if (!groups) return [{ id: "", name: "", options: categoryOptions(base, typeId) }];
  return usedTrees(groups).filter((group) => !group.type_ids.length || group.type_ids.includes(typeId))
    .map((group) => ({ id: group.id, name: group.name, options: group.terms.map((term) => ({ value: term, label: term })) }));
}

/** "Paints / For metal" can be looked at whole, and so can "Paints", which comes before it. */
export function categoryOptions(base: KnowledgeBaseDetail, typeId: string) {
  const groups = base.taxonomy?.groups;
  if (!groups) return [...new Set([...(base.starting_categories ?? []), ...base.categories.map((row) => row.name)])].map((name) => ({ value: name, label: name }));
  return groups.filter((group) => !group.type_ids.length || group.type_ids.includes(typeId))
    .flatMap((group) => group.terms.map((name) => ({ value: name, label: name, description: group.name })));
}

function categoryOption({ name, cards }: CountedLabel) {
  const parts = name.split(" / ");
  return { value: name, label: parts[parts.length - 1], description: parts.slice(0, -1).join(" / ") || undefined, depth: parts.length - 1, count: cards };
}

const tagOption = ({ name, cards }: CountedLabel) => ({ value: encodeURIComponent(name), label: name, count: cards });

/** The base with the tags that fit what is typed, when it has more than it lists. */
export function useTagHints<Base extends KnowledgeBaseDetail | undefined>(base: Base): { base: Base; onSearch?: (text: string) => void } {
  const [text, setText] = useState("");
  const many = Boolean(base?.more_tags);
  const query = useQuery({
    queryKey: ["knowledge", "base", base?.id, "tags", text],
    queryFn: () => fetchTags(base?.id ?? "", text),
    enabled: many && Boolean(text),
    placeholderData: (previous) => previous,
  });
  if (!base || !many) return { base };
  const listed = new Set(base.tags.map((tag) => tag.name));
  const found = (text && query.data?.tags) || [];
  return { base: { ...base, tags: [...base.tags, ...found.filter((tag) => !listed.has(tag.name))] }, onSearch: setText };
}

/** The named filters as fields of the filter panel; one with nothing to choose is left out. */
export function filterFields(base: KnowledgeBaseDetail, type: CardType | undefined, names: readonly string[], people: readonly Person[], t: Translate, onTag?: (text: string) => void): DsFilterField[] {
  const own = new Map(
    (type?.fields ?? []).filter((field) => field.filter_type).map((field) => {
      const view = { id: field.key, label: field.label, type: field.filter_type, options: field.options, path: field.key, source: "input" } as OperatorFilterView;
      const [filter] = operatorFilterFields([view], t);
      return [operatorFilterKey(view), filter.multiple ? { ...filter, options: inList(field.options) } : filter];
    }),
  );
  const fields = names.map((name): DsFilterField | undefined => {
    switch (name) {
      case "review":
        return { key: name, label: t("react.knowledge.review", "Review"), options: [
          { value: "due", label: t("react.knowledge.notice_review", "Due for review") },
          ...(base.system ? [{ value: "absent", label: t("react.knowledge.notice_absent", "No longer in the system") }] : []),
        ] };
      case "category":
        return { key: name, label: t("react.knowledge.category", "Category"), options: type && base.taxonomy?.categories_managed ? categoryOptions(base, type.id) : base.categories.map(categoryOption) };
      case "tag":
        return { key: name, label: t("react.knowledge.tag", "Tag"), options: base.tags.map(tagOption), multiple: true, onSearch: onTag };
      case "owner":
        return { key: name, label: t("react.knowledge.owner", "Responsible person"), options: people.map((person) => ({ value: person.id, label: person.name || person.username })) };
      default:
        return own.get(name);
    }
  });
  return fields.filter((field) => field !== undefined).filter((field) => field.input || field.options.length > 0);
}

/** The base's own types, and in a system description those of the standard. */
export function typeOptions(base: KnowledgeBaseDetail): { value: string; label: string }[] {
  return [
    ...describedTypes(base).map((item) => ({ value: item.type, label: item.name })),
    ...base.types.map((item) => ({ value: item.id, label: item.name })),
  ];
}

export function searchFilterFields(base: KnowledgeBaseDetail, type: CardType | undefined, t: Translate, onTag?: (text: string) => void): DsFilterField[] {
  const own = (type?.fields ?? []).filter((field) => field.filter_type).map((field) => `f.${field.key}`);
  const types = { key: "entity_type", label: t("react.knowledge.entity_type", "Type"), options: typeOptions(base) };
  return [...(types.options.length ? [types] : []), ...filterFields(base, type, [...SEARCH_FILTERS, ...own], [], t, onTag)];
}

/** What the server is asked for: only filters that are still offered, whatever was kept. */
export function filterRequest(fields: readonly DsFilterField[], values: FilterValues): Record<string, string | string[]> {
  const request: Record<string, string | string[]> = {};
  for (const field of fields) {
    const value = values[field.key];
    if (!value) continue;
    request[field.key] = field.multiple ? value.split(",").filter(Boolean).map(decodeURIComponent) : value;
  }
  return request;
}

/** Another type has other fields, so their filters go; the common ones stay. */
export function withType(values: FilterValues, typeId: string): FilterValues {
  const common = Object.entries(values).filter(([key]) => !key.startsWith("f.") && key !== "category");
  return { ...Object.fromEntries(common), entity_type: typeId };
}
