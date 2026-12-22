import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link } from "react-router";

import { DsAlert, DsBadge, DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchRelationKinds, type KindType, type RelationKind } from "@/pages/knowledge-base/api";
import { ComputedSets } from "@/pages/knowledge-base/computed-sets";
import { errorText, kindMeaning, kindReads, relationKindPath, relationKindsPath } from "@/pages/knowledge-base/labels";

import "@/pages/knowledge-base/knowledge-base.css";

const typeNames = (types: KindType[]) => [...new Set(types.map((type) => type.name))].join(", ");

/** What a link between two cards can mean in this company. */
export function KnowledgeRelationKindsPage() {
  const { t } = useI18n();
  const manager = usePermissions().has("knowledge.manage");
  const query = useQuery({ queryKey: ["knowledge", "relation-kinds"], queryFn: fetchRelationKinds, retry: false });
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_bases", "Opening company knowledge")} />;
  if (!query.data) return <PageContainer width="wide"><DsAlert title={errorText(query.error, t)} tone="danger" /></PageContainer>;
  const title = t("react.knowledge.relation_kinds", "Kinds of links");
  const any = t("react.knowledge.any_card", "Any card");
  const columns: DsTableColumn<RelationKind>[] = [
    {
      key: "name",
      header: t("react.knowledge.base_name", "Name"),
      cell: (kind) => (
        <span className="fs-knowledge-badges">
          {manager && !kind.built_in ? <Link className="fs-link" to={relationKindPath(kind.kind)}>{kind.name}</Link> : kindReads(kind, false, t)}
          {kind.hidden ? <DsBadge tone="orange">{t("react.knowledge.kind_hidden", "Hidden")}</DsBadge> : null}
          {kind.built_in ? <DsBadge>{t("react.knowledge.kind_built_in", "Built in")}</DsBadge> : null}
        </span>
      ),
    },
    { key: "reverse", header: t("react.knowledge.kind_reverse", "From the other card"), cell: (kind) => kindReads(kind, true, t) },
    { key: "meaning", header: t("react.knowledge.kind_meaning", "What it means"), cell: (kind) => kindMeaning(kind, t) },
    { key: "types", header: t("react.knowledge.kind_connects", "Connects"), cell: (kind) => (kind.from_types.length || kind.to_types.length ? `${typeNames(kind.from_types) || any} → ${typeNames(kind.to_types) || any}` : any) },
    ...(manager ? [{ key: "links", header: t("react.knowledge.kind_links", "Links"), align: "right" as const, cell: (kind: RelationKind) => kind.link_count ?? 0 }] : []),
  ];
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={manager ? <Button asChild><Link to={`${relationKindsPath}/new`}><Plus aria-hidden="true" />{t("react.knowledge.new_relation_kind", "New kind of link")}</Link></Button> : undefined}
        description={t("react.knowledge.relation_kinds_detail", "Cards can be linked to each other, and you decide what a link says. For example, a board is usually fixed with a certain screw, or a walk suits a group of guests. Everyone who reads knowledge sees these names.")}
        eyebrow={t("react.knowledge.title", "Company knowledge")}
        title={title}
      />
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        <DsTable ariaLabel={title} columns={columns} rowKey={(kind) => kind.kind} rows={query.data.kinds} />
      </article>
      {query.data.computed_links?.length ? <ComputedSets sets={query.data.computed_links} /> : null}
    </PageContainer>
  );
}
