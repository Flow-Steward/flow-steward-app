import { useQuery } from "@tanstack/react-query";

import { DsRadio } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchStructures, type BaseStructure } from "@/pages/knowledge-base/api";

/** What a new base starts with: nothing, unless the administrator picks a structure that an
 * installed extension offers. Without such an extension there is nothing to ask. */
export function PackageSelection({ chosen, onChoose }: Readonly<{ chosen: BaseStructure | null; onChoose: (structure: BaseStructure | null) => void }>) {
  const { t } = useI18n();
  const query = useQuery({ queryKey: ["knowledge", "structures"], queryFn: fetchStructures });
  const structures = query.data?.templates ?? [];
  if (!structures.length) return null;
  const keyOf = (item: BaseStructure) => `${item.extension_id}:${item.template_id}`;
  return (
    <fieldset className="fs-field-group">
      <legend>{t("react.knowledge.start_with", "Start with")}</legend>
      <div className="fs-field-group-body fs-knowledge-rows">
        <DsRadio checked={!chosen} name="structure" onChange={() => onChoose(null)} value="">
          {t("react.knowledge.start_empty", "An empty knowledge base")}
        </DsRadio>
        {structures.map((item) => (
          <DsRadio checked={chosen !== null && keyOf(chosen) === keyOf(item)} key={keyOf(item)} name="structure" onChange={() => onChoose(item)} value={keyOf(item)}>
            <span>
              <strong>{item.name}</strong>
              {item.description ? `: ${item.description}` : ""}
              {item.publisher ? ` (${item.publisher})` : ""}
            </span>
          </DsRadio>
        ))}
      </div>
      {chosen ? (
        <span className="fs-field-helper">
          {[
            ...chosen.types.map((type) => (type.fields.length ? `${type.name}: ${type.fields.join(", ")}` : type.name)),
            ...(chosen.categories.length ? [t("react.knowledge.start_categories", "Categories: {names}", { names: chosen.categories.join(", ") })] : []),
          ].join(". ")}
          {". "}
          {t("react.knowledge.start_own", "It becomes a base of your company, and you can change all of it.")}
        </span>
      ) : null}
    </fieldset>
  );
}
