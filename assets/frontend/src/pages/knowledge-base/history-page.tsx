import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";

import { DsAlert, DsPageHeader, PageContainer } from "@/components/shared/design-system";
import { DsAccordion } from "@/components/shared/ds-accordion";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { fetchBase, fetchCardRuns, fetchHistory, restoreCard } from "@/pages/knowledge-base/api";
import { CardComparison, CardText } from "@/pages/knowledge-base/card-content";
import { authorName, cardPath, errorText } from "@/pages/knowledge-base/labels";

import "@/pages/knowledge-base/knowledge-base.css";

/** The runs that read or changed the card: what to check after a mistake in it was found. */
function CardRuns({ baseId, cardId, timezone }: Readonly<{ baseId: string; cardId: string; timezone: string }>) {
  const { t } = useI18n();
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "card", cardId, "runs"], queryFn: () => fetchCardRuns(baseId, cardId), retry: false });
  const runs = query.data?.runs ?? [];
  if (!runs.length) return null;
  return (
    <section aria-label={t("react.knowledge.runs", "Used in runs")} className="fs-field">
      <span className="fs-field-label">{t("react.knowledge.runs", "Used in runs")}</span>
      <ul className="fs-knowledge-rows">
        {runs.map((run) => (
          <li key={`${run.job_id}-${run.step_id}-${run.revision}`}>
            <Link to={`/jobs/${encodeURIComponent(run.job_id)}`}>{run.workflow_name || run.job_id}</Link>
            {` · ${t("react.knowledge.version", "Version {revision}", { revision: run.revision })} · ${formatUserDateTime(run.used_at, timezone)}`}
          </li>
        ))}
      </ul>
      {query.data?.more ? <p>{t("react.knowledge.runs_more", "Only the latest runs are shown.")}</p> : null}
    </section>
  );
}

/** Every kept version of a card, each compared with the one before it. */
export function KnowledgeHistoryPage() {
  const { t } = useI18n();
  const { baseId = "", cardId = "" } = useParams();
  const navigate = useNavigate();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const publisher = usePermissions().has("knowledge.publish");
  const manager = usePermissions().has("knowledge.manage");
  const [openId, setOpenId] = useState<string | null>(null);
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "card", cardId, "history"], queryFn: () => fetchHistory(baseId, cardId), retry: false });
  // The names of the fields; without them a comparison still shows the rest.
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const restore = useMutation({
    mutationFn: (revision: number) => restoreCard(baseId, cardId, revision),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      await navigate(cardPath(baseId, cardId));
    },
  });
  if (query.isPending || base.isPending) return <PageLoadingState label={t("react.knowledge.loading_history", "Opening the history")} />;
  const history = query.data;
  if (!history?.revisions.length) {
    return <PageContainer width="wide"><DsAlert title={errorText(query.error, t)} tone="danger" /></PageContainer>;
  }
  const { revisions } = history;
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={history.published_revision ? <Button asChild variant="secondary"><Link to={cardPath(baseId, cardId)}>{t("react.knowledge.open_card", "Open the card")}</Link></Button> : undefined}
        description={history.published_revision ? t("react.knowledge.history_detail", "Published versions, newest first.") : t("react.knowledge.error_withdrawn", "This card was withdrawn and is no longer published.")}
        eyebrow={t("react.knowledge.history", "History")}
        title={revisions[0].content.title}
      />
      {restore.isError ? <DsAlert title={errorText(restore.error, t)} tone="danger" /> : null}
      <DsAccordion
        items={revisions.map((row, index) => ({
          id: String(row.revision),
          header: `${t("react.knowledge.version", "Version {revision}", { revision: row.revision })}${row.current ? ` · ${t("react.knowledge.current", "current")}` : ""} · ${formatUserDateTime(row.published_at, timezone)} · ${authorName(row.published_by, t)}`,
          panel: (
            <div className="fs-page-sections">
              {revisions[index + 1] ? <CardComparison after={row.content} before={revisions[index + 1].content} base={base.data} /> : <CardText text={row.content.description} />}
              {row.current || !publisher || !base.data || base.data.read_only || base.data.workflow_only ? null : (
                <div className="fs-knowledge-actions">
                  <Button busy={restore.isPending} busyLabel={t("react.knowledge.publishing", "Publishing…")} onClick={() => restore.mutate(row.revision)} type="button" variant="secondary">
                    {t("react.knowledge.publish_version", "Publish this version again")}
                  </Button>
                </div>
              )}
            </div>
          ),
        }))}
        onOpenChange={setOpenId}
        openId={openId}
      />
      {manager ? <CardRuns baseId={baseId} cardId={cardId} timezone={timezone} /> : null}
    </PageContainer>
  );
}
