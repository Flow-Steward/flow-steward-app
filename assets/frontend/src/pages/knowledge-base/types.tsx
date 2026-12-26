import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link } from "react-router";

import { DsAlert, DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchBase, type CardType } from "@/pages/knowledge-base/api";
import { basePath, errorText, typePath, typesPath } from "@/pages/knowledge-base/labels";

import "@/pages/knowledge-base/knowledge-base.css";

/** The card types of one base, for its administrator. */
export function KnowledgeTypesPage({ baseId }: Readonly<{ baseId: string }>) {
  const { t } = useI18n();
  const query = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  const base = query.data;
  if (!base) return <PageContainer width="wide"><DsAlert title={errorText(query.error, t)} tone="danger" /></PageContainer>;
  if (base.read_only || base.status !== "active") return <PageContainer width="wide"><DsAlert title={t("react.knowledge.no_editable", "No editable knowledge bases")} /></PageContainer>;
  const title = t("react.knowledge.types", "Entity types");
  const columns: DsTableColumn<CardType>[] = [
    { key: "name", header: t("react.knowledge.entity_type", "Type"), cell: (type) => <Link className="fs-link" to={typePath(baseId, type.id)}>{type.name}</Link> },
    { key: "fields", header: t("react.knowledge.fields", "Fields"), cell: (type) => type.fields.map((field) => field.label).join(", ") || "—" },
    { key: "cards", header: t("react.knowledge.cards", "Cards"), align: "right", cell: (type) => type.card_count },
  ];
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <span className="fs-knowledge-actions">
            <Button asChild variant="secondary"><Link to={basePath(baseId)}>{t("react.knowledge.back_to_cards", "Open the cards")}</Link></Button>
            <Button asChild><Link to={`${typesPath(baseId)}/new`}><Plus aria-hidden="true" />{t("react.knowledge.new_type", "New type")}</Link></Button>
          </span>
        }
        description={t("react.knowledge.types_detail", "A type gives its cards their own fields and their own list. For example, a supplier has a city and a contract end date, and a product has a price.")}
        eyebrow={base.name}
        title={title}
      />
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        <DsTable
          ariaLabel={title}
          columns={columns}
          rowKey={(type) => type.id}
          rows={base.types}
          state={base.types.length ? null : (
            <div className="fs-table-state">
              <strong>{t("react.knowledge.no_types", "No types yet")}</strong>
              <span>{t("react.knowledge.no_types_detail", "Cards work without a type too: then they have a title and a text.")}</span>
            </div>
          )}
        />
      </article>
    </PageContainer>
  );
}
