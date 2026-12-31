import { useI18n } from "@/lib/i18n/useI18n";
import { RegistryCatalogSurface } from "@/pages/registry/shared/catalog-surface";

export function RegistryDataContractsPage() {
  const { t } = useI18n();
  return (
    <RegistryCatalogSurface
      createLabel={t("react.registry.structure", "Structure")}
      description={t("react.registry.structures_list_help", "A structure says which fields a JSON or list value must have. Here are the shared ones, which several skills can use. A structure described inside a skill belongs to that skill and stays there.")}
      endpoint="/api/data-contracts"
      idKey="contract_id"
      listQueryKey={["registry", "data-contracts"]}
      listGridId="contracts-grid"
      title={t("react.registry.structures", "Structures")}
    />
  );
}
