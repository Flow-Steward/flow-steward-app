import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link, useParams } from "react-router";

import { AI_AGENTS_PATH } from "@/components/layout/agent-expiry-banner";
import { DsAlert, DsPageHeader, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { useAuth } from "@/lib/auth/useAuth";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { fetchBase, fetchBases, fetchDrafts, takesCards, type DraftSummary, type KnowledgeBaseDetail, type SystemDescription } from "@/pages/knowledge-base/api";
import { BaseActions } from "@/pages/knowledge-base/base-actions";
import { DraftStatus } from "@/pages/knowledge-base/card-status";
import { CardTable, WithdrawnCards } from "@/pages/knowledge-base/card-table";
import { audienceLabel, baseKindLabel, basePath, cardPath, draftAuthor, draftPath, draftTitle, errorText, filesPath, importPath, placeLabel, typesPath, uploadName } from "@/pages/knowledge-base/labels";
import { DraftsTable } from "@/pages/knowledge-base/drafts-table";
import { LoadRequest } from "@/pages/knowledge-base/load-request";
import { LinkedCondition } from "@/pages/knowledge-base/linked-cards";
import { useLinkedTo } from "@/pages/knowledge-base/linked-to";
import { KnowledgeSearch } from "@/pages/knowledge-base/search";

import "@/pages/knowledge-base/knowledge-base.css";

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

/** What is published or thrown away only as a whole, one line each: an imported description, or
 * the state of a source that a workflow read. */
function WholeDrafts({ baseId, drafts, publishable }: Readonly<{ baseId: string; drafts: DraftSummary[]; publishable: boolean }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const username = useAuth().session?.user?.username ?? "";
  const title = t("react.knowledge.whole_drafts", "Waiting to be published as a whole");
  const columns: DsTableColumn<DraftSummary>[] = [
    {
      key: "title",
      header: t("react.knowledge.draft", "Draft"),
      cell: (draft) => <Link className="fs-link" to={draftPath(baseId, draft.id)}>{draftTitle(draft, t, timezone)}</Link>,
    },
    { key: "author", header: t("react.knowledge.author", "Author"), cell: (draft) => draftAuthor(draft, t) },
    { key: "status", header: t("react.knowledge.status", "Status"), cell: (draft) => <DraftStatus own={draft.author === username} status={draft.status} /> },
    { key: "updated", header: t("react.knowledge.updated", "Updated"), cell: (draft) => formatUserDateTime(draft.updated_at, timezone) },
  ];
  return <DraftsTable className="fs-knowledge-data" columns={columns} criteria={baseId} drafts={drafts} publishable={publishable} title={title} />;
}

/** What a person settles about an upload before its cards can be published, such as a line of a
 * file that could not be read, or a type that does not exist yet. */
function OpenQuestions({ drafts }: Readonly<{ drafts: DraftSummary[] }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  return (
    <DsAlert title={t("react.knowledge.open_questions", "Something has to be settled before these cards can be published")} tone="warning">
      <ul>
        {drafts.map((draft) => (
          <li key={draft.id}>
            <Link className="fs-link" to={draftPath(draft.base_id, draft.id)}>{uploadName(draft, t, timezone)}</Link>
            {": "}{t("react.knowledge.questions_count", "questions: {count}", { count: draft.questions ?? 0 })}
          </li>
        ))}
      </ul>
    </DsAlert>
  );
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
  const writable = base && takesCards(base) && permissions.has("knowledge.draft");
  // A draft from before only workflows change the cards can still be looked at and discarded.
  const drafting = active && !base?.read_only && permissions.has("knowledge.draft");
  const drafts = useQuery({ queryKey: ["knowledge", "base", baseId, "drafts"], queryFn: () => fetchDrafts(baseId), enabled: Boolean(drafting) });
  const timezone = useUserTimezone();
  const waiting = drafts.data?.drafts ?? [];
  const whole = waiting.filter((draft) => draft.whole);
  // Without an answer about drafts the published cards are shown all the same.
  const known = !drafting || drafts.isSuccess || drafts.isError;
  const uploads = known ? waiting.filter((draft) => !draft.whole && draft.card_count) : undefined;
  const questions = waiting.filter((draft) => draft.questions);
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
              <>
                <Button asChild variant="secondary"><Link to={`${basePath(baseId)}/taxonomies`}>{t("react.knowledge.taxonomies", "Taxonomies")}</Link></Button>
                <Button asChild variant="secondary"><Link to={typesPath(baseId)}>{t("react.knowledge.types", "Entity types")}</Link></Button>
              </>
            ) : null}
            {active && !base.publisher ? <Button asChild variant="secondary"><Link to={filesPath(baseId)}>{t("react.knowledge.documents", "Documents")}</Link></Button> : null}
            <BaseActions base={base} manager={manager} writable={Boolean(writable)} onDone={setMessage} />
          </span>
        }
        description={[baseKindLabel(base.kind, t), placeLabel(base, t), audienceLabel(base.audience, t), base.publisher || base.owner_name, base.description].filter(Boolean).join(" · ")}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        title={base.name}
      />
      {message ? <DsAlert title={message} tone="success" /> : null}
      {base.status === "archived" ? (
        <DsAlert title={t("react.knowledge.is_archived", "This knowledge base is archived")}>
          {base.read_only
            ? t("react.knowledge.is_archived_extension", "Its extension is disabled. Nobody can find or read its cards until an administrator enables the extension.")
            : t("react.knowledge.is_archived_detail", "Nobody can find or read its cards, here or through an assistant. An administrator can bring it back.")}
        </DsAlert>
      ) : null}
      {active && base.read_only ? (
        <DsAlert title={t("react.knowledge.from_publisher", "This knowledge base comes with an extension from {publisher}, version {version}", { publisher: base.publisher ?? "", version: base.extension_version ?? "" })}>
          {t("react.knowledge.from_publisher_detail", "Its cards cannot be changed here, and an update of the extension replaces them. Keep what you want to add in a knowledge base of your company: search shows both.")}
        </DsAlert>
      ) : null}
      {active && base.workflow_only ? (
        <DsAlert title={t("react.knowledge.workflow_only", "The cards come from another system, and only workflows change them")}>
          <p>{t("react.knowledge.workflow_only_detail", "Correct the data in that system. The next run of the workflow brings it here.")}</p>
          <p>{base.filled_at ? t("react.knowledge.filled_at", "Last checked by a workflow: {date}", { date: formatUserDateTime(base.filled_at, timezone) }) : t("react.knowledge.never_filled", "No workflow has checked it yet.")}</p>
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
      {whole.length ? <WholeDrafts baseId={baseId} drafts={whole} publishable={permissions.has("knowledge.publish")} /> : null}
      {questions.length ? <OpenQuestions drafts={questions} /> : null}
      {active && !base.card_count && known && !waiting.length && writable && !base.system ? (
        <LoadRequest
          detail={t("react.knowledge.first_hour_detail", "Attach your price list, contracts or rules to ChatGPT or Claude connected to Flow Steward, and send this request. The cards arrive here as a draft for you to check.")}
          name={base.name}
          title={t("react.knowledge.first_hour", "Fill it in an hour")}
        />
      ) : null}
      {active && base.system && (base.system.manifest || (writable && known && !waiting.length)) ? <SystemSummary base={base} system={base.system} writable={Boolean(writable)} /> : null}
      {active && (base.card_count || uploads?.length) ? (
        <>
          {linked ? <LinkedCondition base={base} linked={linked} onChange={setLinked} /> : null}
          {base.card_count ? <KnowledgeSearch base={base} linked={linked} /> : null}
          <CardTable key={JSON.stringify([base.id, linked])} base={base} linked={linked} people={bases.data?.people ?? []} uploads={uploads} working={Boolean(drafting)} />
        </>
      ) : null}
      {active && base.system && !base.system.manifest && writable && waiting.length ? <SystemSummary base={base} system={base.system} writable /> : null}
      {active && !base.card_count && !writable ? <DsAlert title={t("react.knowledge.no_cards", "No cards yet")} /> : null}
      {active && manager && !base.read_only ? <WithdrawnCards baseId={baseId} restorable={!base.workflow_only} /> : null}
    </PageContainer>
  );
}
