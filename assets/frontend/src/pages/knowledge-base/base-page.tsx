import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link, useParams } from "react-router";

import { AI_AGENTS_PATH } from "@/components/layout/agent-expiry-banner";
import { DsAlert, DsBadge, DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { fetchBase, fetchBases, fetchMyDrafts, type DraftSummary, type KnowledgeBaseDetail, type SystemDescription } from "@/pages/knowledge-base/api";
import { BaseActions } from "@/pages/knowledge-base/base-actions";
import { CardTable, WithdrawnCards } from "@/pages/knowledge-base/card-table";
import { audienceLabel, baseKindLabel, basePath, cardPath, draftPath, errorText, filesPath, importPath, placeLabel, typesPath } from "@/pages/knowledge-base/labels";
import { LinkedCondition } from "@/pages/knowledge-base/linked-cards";
import { useLinkedTo } from "@/pages/knowledge-base/linked-to";
import { KnowledgeSearch } from "@/pages/knowledge-base/search";
import { AgentCodeBlock } from "@/pages/settings/account/ai-agents-copy";

import "@/pages/settings/account/ai-agents.css";
import "@/pages/knowledge-base/knowledge-base.css";

/** An empty base starts with the documents the company already has. */
function FirstHour({ base }: Readonly<{ base: KnowledgeBaseDetail }>) {
  const { t } = useI18n();
  const prompt = t(
    "react.knowledge.first_hour_prompt",
    "Read the documents I attach and prepare cards for the Flow Steward knowledge base “{name}”. Make one card per price, service or rule: a short clear title, the full rule in the text, and the document it comes from as the source. Write only what the documents say. If the knowledge base has card types, use them and fill in their fields; leave empty what the documents do not say. If two documents disagree, make both cards and link them as contradicting. Save the cards as one draft with the knowledge_save_draft tool. Do not publish: I will check the draft and publish it myself.",
    { name: base.name },
  );
  return (
    <section className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{t("react.knowledge.first_hour", "Fill it in an hour")}</h2>
        <p className="fs-card-description">{t("react.knowledge.first_hour_detail", "Attach your price list, contracts or rules to ChatGPT or Claude connected to Flow Steward, and send this request. The cards arrive here as a draft for you to check.")}</p>
      </header>
      <div className="fs-card-body">
        <AgentCodeBlock label={t("react.knowledge.first_hour_request", "Request for the assistant")} prose text={prompt} />
      </div>
    </section>
  );
}

/** What the description of the system rests on, or how to get one. */
function SystemSummary({ base, system, writable }: Readonly<{ base: KnowledgeBaseDetail; system: SystemDescription; writable: boolean }>) {
  const { t } = useI18n();
  const { manifest } = system;
  return (
    <section className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{t("react.knowledge.system_description", "Description of the system")}</h2>
        <p className="fs-card-description">
          {manifest
            ? t("react.knowledge.system_studied", "{environment}, revision {revision}, studied on {date}", { environment: manifest.environment, revision: manifest.revision, date: formatCalendarDay(manifest.studied_on) })
            : t("react.knowledge.system_first", "A coding agent such as Claude Code or Codex studies the code, the database structure and the documents of the system and writes a folder with its description. It uses the skill “flow-steward-describe-system” from the Flow Steward Developer plugin. Import the folder here: you see every card before anything is published.")}
        </p>
      </header>
      <footer className="fs-card-footer fs-knowledge-actions">
        {manifest && system.card_id ? <Button asChild variant="secondary"><Link to={cardPath(base.id, system.card_id)}>{t("react.knowledge.system_what", "What was studied")}</Link></Button> : null}
        {manifest ? null : <Button asChild variant="secondary"><Link to={AI_AGENTS_PATH}>{t("react.knowledge.system_plugin", "Get the plugin")}</Link></Button>}
        {writable ? <Button asChild variant={manifest ? "secondary" : "primary"}><Link to={importPath(base.id)}>{manifest ? t("react.knowledge.import_again", "Import a newer description") : t("react.knowledge.import_system", "Import a system description")}</Link></Button> : null}
      </footer>
    </section>
  );
}

function MyDrafts({ baseId, drafts }: Readonly<{ baseId: string; drafts: DraftSummary[] }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const title = t("react.knowledge.my_drafts", "Your drafts");
  const columns: DsTableColumn<DraftSummary>[] = [
    {
      key: "title",
      header: t("react.knowledge.draft", "Draft"),
      cell: (draft) => <Link className="fs-link" to={draftPath(baseId, draft.id)}>{draft.first_title || t("react.knowledge.untitled", "Untitled")}</Link>,
    },
    { key: "cards", header: t("react.knowledge.cards", "Cards"), align: "right", cell: (draft) => draft.card_count },
    { key: "status", header: t("react.knowledge.status", "Status"), cell: (draft) => <DraftStatus status={draft.status} /> },
    { key: "updated", header: t("react.knowledge.updated", "Updated"), cell: (draft) => formatUserDateTime(draft.updated_at, timezone) },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable ariaLabel={title} columns={columns} rowKey={(draft) => draft.id} rows={drafts} />
    </article>
  );
}

export function DraftStatus({ status }: Readonly<{ status: DraftSummary["status"] }>) {
  const { t } = useI18n();
  if (status === "submitted") return <DsBadge>{t("react.knowledge.status_submitted", "Waiting for review")}</DsBadge>;
  if (status === "returned") return <DsBadge tone="orange">{t("react.knowledge.status_returned", "Returned to you")}</DsBadge>;
  return <DsBadge>{t("react.knowledge.status_open", "Not sent")}</DsBadge>;
}

export function KnowledgeBasePage() {
  const { t } = useI18n();
  const { baseId = "" } = useParams();
  const permissions = usePermissions();
  const manager = permissions.has("knowledge.manage");
  const [message, setMessage] = useState("");
  const [linked, setLinked] = useLinkedTo();
  const baseQuery = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const base = baseQuery.data;
  const bases = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(), enabled: manager });
  const active = base?.status === "active";
  const writable = active && !base?.read_only && permissions.has("knowledge.draft");
  const drafts = useQuery({ queryKey: ["knowledge", "base", baseId, "drafts"], queryFn: () => fetchMyDrafts(baseId), enabled: Boolean(writable) });
  if (baseQuery.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  if (!base) {
    return (
      <PageContainer width="wide">
        <DsAlert title={errorText(baseQuery.error, t)} tone="danger" />
      </PageContainer>
    );
  }
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <span className="fs-knowledge-actions">
            {writable ? (
              <Button asChild>
                <Link to={`${basePath(baseId)}/cards/new`}><Plus aria-hidden="true" />{t("react.knowledge.new_card", "New card")}</Link>
              </Button>
            ) : null}
            {manager && active && !base.read_only ? (
              <Button asChild variant="secondary"><Link to={typesPath(baseId)}>{t("react.knowledge.types", "Card types")}</Link></Button>
            ) : null}
            {active ? <Button asChild variant="secondary"><Link to={filesPath(baseId)}>{t("react.knowledge.documents", "Documents")}</Link></Button> : null}
            <BaseActions base={base} manager={manager} writable={Boolean(writable)} onDone={setMessage} />
          </span>
        }
        description={[baseKindLabel(base.kind, t), placeLabel(base, t), audienceLabel(base.audience, t), base.owner_name, base.description].filter(Boolean).join(" · ")}
        eyebrow={t("react.knowledge.title", "Company knowledge")}
        title={base.name}
      />
      {message ? <DsAlert title={message} tone="success" /> : null}
      {base.status === "archived" ? (
        <DsAlert title={t("react.knowledge.is_archived", "This knowledge base is archived")}>
          {t("react.knowledge.is_archived_detail", "Nobody can find or read its cards, here or through an assistant. An administrator can bring it back.")}
        </DsAlert>
      ) : null}
      {base.warnings?.includes("owner_cannot_read") ? (
        <DsAlert title={t("react.knowledge.owner_cannot_read", "The responsible person cannot read this base")} tone="warning">
          {t("react.knowledge.owner_cannot_read_detail", "Choose another person in the settings, or change who can read it.")}
        </DsAlert>
      ) : null}
      {base.warnings?.includes("place_missing") ? (
        <DsAlert title={t("react.knowledge.place_missing", "The workspace or project of this knowledge base was deleted")} tone="warning">
          {t("react.knowledge.place_missing_detail", "The cards are kept. Open the settings and choose what the knowledge base belongs to now.")}
        </DsAlert>
      ) : null}
      {drafts.data?.drafts.length ? <MyDrafts baseId={baseId} drafts={drafts.data.drafts} /> : null}
      {active && !base.card_count && writable && !base.system ? <FirstHour base={base} /> : null}
      {active && base.system && (base.system.manifest || writable) ? <SystemSummary base={base} system={base.system} writable={Boolean(writable)} /> : null}
      {active && base.card_count ? (
        <>
          {linked ? <LinkedCondition base={base} linked={linked} onChange={setLinked} /> : null}
          <KnowledgeSearch base={base} linked={linked} />
          <CardTable base={base} linked={linked} people={bases.data?.people ?? []} />
        </>
      ) : null}
      {active && !base.card_count && !writable ? <DsAlert title={t("react.knowledge.no_cards", "No cards yet")} /> : null}
      {active && manager ? <WithdrawnCards baseId={baseId} /> : null}
    </PageContainer>
  );
}
