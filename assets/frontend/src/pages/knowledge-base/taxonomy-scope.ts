import type { I18nContextValue } from "@/lib/i18n/context";
import type { ManagementBase, Taxonomy } from "@/pages/knowledge-base/api";
import { usedTrees } from "@/pages/knowledge-base/card-filters";

/** A taxonomy with the base that keeps it. Types of any base can use it. */
export type KeptTaxonomy = { base: ManagementBase; group: Taxonomy };

export const allTaxonomies = (bases: ManagementBase[]): KeptTaxonomy[] =>
  bases.flatMap((base) => usedTrees(base.taxonomy.groups).map((group) => ({ base, group })));

/** Every card of the base that keeps it. Types of other bases can be named beside that. */
export const isWholeBase = (group: Taxonomy) => !group.all_bases && (group.all_types ?? !group.type_ids.length);

/** Whether the cards of a type choose from the taxonomy. Without a type: cards of the base that have none. */
export function usesTaxonomy({ base, group }: KeptTaxonomy, baseId: string, typeId = "") {
  return Boolean(group.all_bases) || (Boolean(typeId) && group.type_ids.includes(typeId)) || (base.id === baseId && isWholeBase(group));
}

export const taxonomyName = (group: Taxonomy, t: I18nContextValue["t"]) => group.name || t("react.knowledge.categories", "Categories");

/** "Product · Shop": bases have types and taxonomies of the same name. */
export const nameInBase = (name: string, base: Pick<ManagementBase, "name">) => `${name} · ${base.name}`;

/** "Service, Product · Shop": a type of another base is named with its base. */
export function scopeNames(bases: ManagementBase[], { base, group }: KeptTaxonomy, t: I18nContextValue["t"]) {
  if (group.all_bases) return t("react.knowledge.all_types", "All types");
  const named = bases.flatMap((owner) => owner.types.filter((type) => group.type_ids.includes(type.id))
    .map((type) => ({ own: owner.id === base.id, name: owner.id === base.id ? type.name : nameInBase(type.name, owner) })));
  named.sort((a, b) => Number(b.own) - Number(a.own));
  return [...(isWholeBase(group) ? [t("react.knowledge.all_types_in", "All types in {base}", { base: base.name })] : []), ...named.map((item) => item.name)].join(", ") || "—";
}
