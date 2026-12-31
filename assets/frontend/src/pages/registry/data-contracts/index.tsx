import { useI18n } from "@/lib/i18n/useI18n";
import { RegistryCatalogSurface } from "@/pages/registry/shared/catalog-surface";

export function RegistryDataContractsPage() {
  const { t } = useI18n();
  return (
    <RegistryCatalogSurface
      description={t("react.registry.structures_help", "What JSON and list values must contain. One structure can be used by several skills.")}
      endpoint="/api/data-contracts"
      idKey="contract_id"
      listQueryKey={["registry", "data-contracts"]}
      listGridId="contracts-grid"
      readOnlyNotice={t("react.registry.structures_notice", "Open a structure to see its fields. Structures made by the platform are read-only.")}
      readOnly
      secondaryLinks={[
        { label: t("react.registry.view_field_catalog", "View Field Catalog"), to: "/registry/fields" },
        { label: t("react.registry.view_published_blocks", "View Published Blocks"), to: "/registry/published-blocks" },
      ]}
      title={t("react.registry.structures", "Structures")}
    />
  );
}
