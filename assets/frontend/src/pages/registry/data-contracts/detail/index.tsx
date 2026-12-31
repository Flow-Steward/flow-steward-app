import { useI18n } from "@/lib/i18n/useI18n";
import { PageContainer } from "@/components/shared/design-system";
import { RegistryDetailSurface } from "@/pages/registry/shared/catalog-detail-surface";

import { SharedStructurePanel } from "./structure-panel";

export function RegistryDataContractsDetailPage() {
  const { t } = useI18n();
  return (
    <PageContainer width="standard">
      <RegistryDetailSurface
        endpoint="/api/data-contracts"
        idKey="contract_id"
        idParam="contractId"
        listPath="/registry/data-contracts"
        readOnly
        readOnlyNotice={t("react.registry.structure_page_help", "What a JSON or list value must contain. Structures made for shared use can be edited on the Structure tab.")}
        structurePanel={(entity, onSaved) => <SharedStructurePanel contract={entity} onSaved={onSaved} />}
        title={t("react.registry.structures", "Structures")}
      />
    </PageContainer>
  );
}
