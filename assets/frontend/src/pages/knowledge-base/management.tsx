import { useQuery } from "@tanstack/react-query";
import { Navigate } from "react-router";

import { DsAlert, DsPageHeader, PageContainer } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { useHasPermission } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchBases, fetchManagementStructure } from "@/pages/knowledge-base/api";
import { errorText } from "@/pages/knowledge-base/labels";
import { AdministratorQueue, UnansweredQuestions } from "@/pages/knowledge-base/review";
import { TaxonomiesPage } from "@/pages/knowledge-base/taxonomies";
import { KnowledgeTypesPage } from "@/pages/knowledge-base/types";

import "@/pages/knowledge-base/knowledge-base.css";

type Section = "types" | "taxonomies" | "review" | "unanswered";

export function KnowledgeManagementPage({ section }: Readonly<{ section: Section }>) {
  const { t } = useI18n();
  const manager = useHasPermission("knowledge.manage");
  const catalog = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(), enabled: manager && section === "unanswered" });
  const structures = useQuery({ queryKey: ["knowledge", "structure"], queryFn: fetchManagementStructure, refetchOnWindowFocus: "always", enabled: manager && (section === "types" || section === "taxonomies") });
  if (!manager) return <Navigate replace to="/knowledge" />;
  const heading = t("react.knowledge.title", "Knowledge Base");
  if (section === "types" || section === "taxonomies") {
    if (structures.isPending) return <PageLoadingState label={heading} />;
    const failed = structures.isError ? <PageContainer width="wide"><DsAlert title={errorText(structures.error, t)} tone="danger" /></PageContainer> : null;
    if (!structures.data) return failed;
    // A failed refresh says so above the page, and an open form stays.
    return <>{failed}{section === "types" ? <KnowledgeTypesPage bases={structures.data.bases} /> : <TaxonomiesPage bases={structures.data.bases} />}</>;
  }
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={section === "unanswered" ? t("react.knowledge.unanswered_detail", "What people and assistants asked in the last 30 days and no card or workflow could answer.") : ""}
        eyebrow={heading}
        title={section === "review" ? t("react.knowledge.status_submitted", "Waiting for review") : t("react.knowledge.unanswered_title", "Unanswered questions")}
      />
      {section === "review" ? <AdministratorQueue /> : <>
        {catalog.isPending ? <PageLoadingState label={heading} /> : null}
        {catalog.isError ? <DsAlert title={errorText(catalog.error, t)} tone="danger" /> : null}
        {catalog.data ? <UnansweredQuestions bases={catalog.data.bases} /> : null}
      </>}
    </PageContainer>
  );
}
