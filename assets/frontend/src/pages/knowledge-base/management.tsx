import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, useNavigate, useParams } from "react-router";

import { DsAlert, DsPageHeader, DsSelect, PageContainer } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { useHasPermission } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { fetchBases } from "@/pages/knowledge-base/api";
import { basePath, errorText, placeLabel } from "@/pages/knowledge-base/labels";
import { AdministratorQueue, UnansweredQuestions } from "@/pages/knowledge-base/review";
import { TaxonomiesPage } from "@/pages/knowledge-base/taxonomies";
import { KnowledgeTypesPage } from "@/pages/knowledge-base/types";

import "@/pages/knowledge-base/knowledge-base.css";

type Section = "types" | "taxonomies" | "review" | "unanswered";

export function KnowledgeManagementPage({ section }: Readonly<{ section: Section }>) {
  const { t } = useI18n();
  const manager = useHasPermission("knowledge.manage");
  const { baseId } = useParams();
  const navigate = useNavigate();
  const catalog = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(), enabled: manager && section !== "review" });
  if (!manager) return <Navigate replace to="/knowledge" />;
  const heading = t("react.knowledge.title", "Knowledge Base");
  if (section === "review") return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader description="" eyebrow={heading} title={t("react.knowledge.status_submitted", "Waiting for review")} />
      <AdministratorQueue />
    </PageContainer>
  );
  if (catalog.isPending) return <PageLoadingState label={heading} />;
  if (catalog.isError) return <PageContainer width="wide"><DsAlert title={errorText(catalog.error, t)} tone="danger" /></PageContainer>;
  const bases = catalog.data.bases.filter((item) => item.status === "active" && !item.read_only);
  if (section === "unanswered") return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader description="" eyebrow={heading} title={t("react.knowledge.unanswered_title", "Unanswered questions")} />
      <UnansweredQuestions bases={bases} />
    </PageContainer>
  );
  const title = section === "types" ? t("react.knowledge.types", "Entity types") : t("react.knowledge.taxonomies", "Taxonomies");
  const path = (id: string) => `${basePath(id)}/${section}`;
  if (!baseId && bases.length === 1) return <Navigate replace to={path(bases[0].id)} />;
  const selected = bases.find((item) => item.id === baseId);
  return (
    <>
      <PageContainer className="fs-page-sections" width="wide">
        {!selected ? <DsPageHeader description="" eyebrow={heading} title={title} /> : null}
        {bases.length ? (
          <div className="fs-knowledge-actions fs-knowledge-switcher">
            <span className="fs-field-label">{t("react.knowledge.base", "Knowledge base")}</span>
            <DsSelect
              ariaLabel={t("react.knowledge.base", "Knowledge base")}
              onChange={(id) => ignoreAsyncResult(navigate(path(id)))}
              options={bases.map((item) => ({ value: item.id, label: item.name, description: placeLabel(item, t) }))}
              placeholder={t("react.knowledge.select_base", "Choose a knowledge base")}
              value={selected?.id ?? ""}
            />
          </div>
        ) : <DsAlert title={t("react.knowledge.no_editable", "No editable knowledge bases")}><Link className="fs-link" to="/knowledge">{t("react.knowledge.all_bases", "All bases")}</Link></DsAlert>}
      </PageContainer>
      {selected && (section === "types" ? <KnowledgeTypesPage baseId={selected.id} /> : <TaxonomiesPage baseId={selected.id} key={selected.id} />)}
    </>
  );
}
