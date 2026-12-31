import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { DsAlert, DsBadge, DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { FileDropzone } from "@/components/workflow-inputs/file-dropzone";
import { useI18n } from "@/lib/i18n/useI18n";
import { checkSystem, fetchBase, importSystem, loadCardsFile, type FolderProblem, type ImportedCard, type SeenImport, type SystemImport } from "@/pages/knowledge-base/api";
import { ManifestFacts } from "@/pages/knowledge-base/card-content";
import { describedTypes } from "@/pages/knowledge-base/standard-model";
import { basePath, draftPath, errorCode, errorText, filesPath } from "@/pages/knowledge-base/labels";
import { LoadRequest, SystemRequest } from "@/pages/knowledge-base/load-request";
import { fileUse, readArchive, readFolder, type ChosenFolder } from "@/pages/knowledge-base/system-folder";
import { useTableRows } from "@/pages/knowledge-base/table-rows";

import "@/pages/knowledge-base/knowledge-base.css";

function ProblemTable({ title, problems }: Readonly<{ title: string; problems: FolderProblem[] }>) {
  const { t } = useI18n();
  const paged = useTableRows(problems, null);
  const columns: DsTableColumn<FolderProblem>[] = [
    { key: "file", header: t("react.knowledge.file", "File"), cell: (problem) => problem.file || "—" },
    { key: "field", header: t("react.knowledge.field", "Field"), cell: (problem) => problem.field || "—" },
    { key: "reason", header: t("react.knowledge.what_is_wrong", "What is wrong"), cell: (problem) => problem.message },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable ariaLabel={title} columns={columns} rowKey={(problem) => `${problem.file}:${problem.field}:${problem.code}:${problem.message}`} rows={paged.items} />
      {paged.footerWhenLong}
    </article>
  );
}

function ChangeBadge({ card }: Readonly<{ card: ImportedCard }>) {
  const { t } = useI18n();
  switch (card.change) {
    case "new":
      return <DsBadge tone="green">{t("react.knowledge.change_new", "New")}</DsBadge>;
    case "changed":
      return <DsBadge>{t("react.knowledge.change_changed", "Changed")}</DsBadge>;
    case "absent":
      return <DsBadge tone="orange">{t("react.knowledge.change_absent", "Not in the folder")}</DsBadge>;
    case "kept":
      return <DsBadge>{t("react.knowledge.change_kept", "Not in the folder, kept")}</DsBadge>;
    default:
      return <DsBadge>{t("react.knowledge.change_none", "No changes")}</DsBadge>;
  }
}

/** What the import does, card by card, before anything is saved. */
function Preview({ result, typeName }: Readonly<{ result: SystemImport; typeName: (type: string) => string }>) {
  const { t } = useI18n();
  const count = (change: ImportedCard["change"]) => result.cards.filter((card) => card.change === change).length;
  const corrected = result.cards.filter((card) => card.corrected_here).length;
  const paged = useTableRows(result.cards, null);
  const title = t("react.knowledge.import_changes", "New: {new}. Changed: {changed}. Without changes: {same}. Not in the folder: {absent}.", {
    new: count("new"),
    changed: count("changed"),
    same: count("unchanged"),
    absent: count("absent") + count("kept"),
  });
  const columns: DsTableColumn<ImportedCard>[] = [
    { key: "title", header: t("react.knowledge.card", "Card"), cell: (card) => <>{card.title}<div className="fs-knowledge-meta">{card.card_key}</div></> },
    {
      key: "change",
      header: t("react.knowledge.status", "Status"),
      cell: (card) => (
        <span className="fs-knowledge-badges">
          <ChangeBadge card={card} />
          {card.corrected_here ? <DsBadge tone="orange">{t("react.knowledge.corrected_here", "Corrected here")}</DsBadge> : null}
        </span>
      ),
    },
    { key: "type", header: t("react.knowledge.entity_type", "Type"), cell: (card) => typeName(card.type) },
  ];
  return (
    <>
      {corrected ? (
        <DsAlert title={t("react.knowledge.import_corrected", "Cards corrected here since the last import: {count}", { count: corrected })} tone="warning">
          {t("react.knowledge.import_corrected_detail", "The draft has the text of the folder. Compare these cards in the draft, or correct the folder first.")}
        </DsAlert>
      ) : null}
      {count("absent") ? (
        <DsAlert title={t("react.knowledge.import_absent", "Published cards that are not in the folder: {count}", { count: count("absent") })} tone="warning">
          {t("react.knowledge.import_absent_detail", "They are not deleted. After you publish the draft they are marked, and assistants do not use them until somebody decides about each one.")}
        </DsAlert>
      ) : null}
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
        <DsTable ariaLabel={t("react.knowledge.cards", "Cards")} columns={columns} rowKey={(card) => card.card_key} rows={paged.items} />
        {paged.footerWhenLong}
      </article>
    </>
  );
}

/** Lines corrected for an older version of the draft were not taken: the newer one comes first. */
function LinesRefused({ baseId, draftId, error }: Readonly<{ baseId: string; draftId: string; error: unknown }>) {
  const { t } = useI18n();
  const newer = ["knowledge_draft_changed", "knowledge_draft_revision_required"].includes(errorCode(error));
  if (!draftId || !newer) return <DsAlert title={errorText(error, t)} tone="danger" />;
  return (
    <DsAlert title={t("react.knowledge.lines_draft_changed", "The draft has changed since you looked at it, so nothing was added")} tone="danger">
      <p>
        {t("react.knowledge.lines_draft_changed_detail", "Open the draft, look at what is new, and load the corrected lines from there.")}{" "}
        <Link className="fs-link" to={draftPath(baseId, draftId)}>{t("react.knowledge.lines_open_draft", "Open the draft")}</Link>
      </p>
    </DsAlert>
  );
}

/** The one window for files of a base: a file of prepared cards becomes a draft at once, and the
 * folder of a system description after it was shown. Nothing is published here. */
export function KnowledgeSystemImportPage() {
  const { t } = useI18n();
  const { baseId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [params] = useSearchParams();
  const draftId = params.get("draft") ?? "";
  const [original, setOriginal] = useState("");
  const [chosen, setChosen] = useState<ChosenFolder | null>(null);
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const check = useMutation({
    mutationFn: async (read: Promise<ChosenFolder>) => {
      const next = await read;
      setChosen(next);
      return checkSystem(baseId, next.folder);
    },
  });
  const load = useMutation({
    mutationFn: (file: File) => loadCardsFile(baseId, file, draftId ? { id: draftId, revision: params.get("revision") ?? "" } : undefined),
    onSuccess: async (loaded) => {
      if (!loaded.draft_id) return;
      await queryClient.invalidateQueries({ queryKey: ["knowledge"], refetchType: "none" });
      await navigate(draftPath(baseId, loaded.draft_id));
    },
  });
  const save = useMutation({
    mutationFn: ({ folder, seen }: { folder: ChosenFolder; seen: SeenImport }) => importSystem(baseId, folder.folder, seen),
    // The person decides again, about what there is now.
    onError: (error, { folder }) => (errorCode(error) === "knowledge_import_changed" ? check.mutate(Promise.resolve(folder)) : undefined),
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"], refetchType: "none" });
      await navigate(saved.draft_id ? draftPath(baseId, saved.draft_id) : basePath(baseId));
    },
  });
  if (base.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  if (!base.data) return <PageContainer width="wide"><DsAlert title={errorText(base.error, t)} tone="danger" /></PageContainer>;
  const described = Boolean(base.data.system) && !draftId;
  const start = () => {
    setOriginal("");
    setChosen(null);
    save.reset();
    check.reset();
    load.reset();
  };
  const read = (next: Promise<ChosenFolder>) => {
    start();
    check.mutate(next);
  };
  const take = (file: File) => {
    start();
    const use = fileUse(file);
    if (use === "archive" && described) check.mutate(readArchive(file));
    else if (use === "document") setOriginal(file.name);
    else load.mutate(file);
  };
  const result = check.isSuccess ? check.data : null;
  const names = new Map(describedTypes(base.data).map((type) => [type.type, type.name]));
  const errors = result?.problems.filter((problem) => problem.level === "error") ?? [];
  const warnings = result?.problems.filter((problem) => problem.level === "warning") ?? [];
  const label = described ? t("react.knowledge.import_choose", "Folder or ZIP file of the description") : t("react.knowledge.load_choose", "File of prepared cards");
  const busy = check.isPending || save.isPending || load.isPending;
  let detail = t("react.knowledge.load_detail", "Your assistant reads the original and prepares this file: text with one card in each line. It is checked line by line and becomes a draft. Nothing is published.");
  if (described) detail = t("react.knowledge.import_detail", "An assistant studies the system and writes its cards. You check them here before anything is published.");
  if (draftId) detail = t("react.knowledge.load_corrected_detail", "Choose the file with the corrected lines. They are added to the same draft.");
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={detail}
        eyebrow={base.data.name}
        title={described ? t("react.knowledge.import_system", "Import a system description") : t("react.knowledge.load_file", "Load a file")}
      />
      {described && !chosen ? <SystemRequest name={base.data.name} /> : null}
      <section className="fs-card">
        {described ? (
          <header className="fs-card-header">
            <h2 className="fs-card-title">{t("react.knowledge.import_received", "Did you receive a folder or a ZIP file?")}</h2>
            <p className="fs-card-description">{t("react.knowledge.import_received_detail", "An assistant that is not connected to Flow Steward gives you the description as files. Load them here: they are checked first, and you see what would change.")}</p>
          </header>
        ) : null}
        <div className="fs-card-body">
          <FileDropzone
            ariaLabel={label}
            disabled={busy}
            files={[]}
            hint={described ? t("react.knowledge.import_hint", "The whole folder as you received it, or its ZIP file") : t("react.knowledge.load_hint", "A text file such as cards.jsonl, up to 10,000 cards and 50 MB")}
            multiple={false}
            onFiles={([file]) => file && take(file)}
            onFolder={described ? (files) => read(readFolder(files)) : undefined}
          />
          <p aria-live="polite" className="fs-knowledge-meta">
            {check.isPending || load.isPending ? t("react.knowledge.checking", "Checking…") : null}
            {!check.isPending && chosen ? t("react.knowledge.import_chosen", "Chosen: {name}", { name: chosen.name }) : null}
          </p>
        </div>
      </section>
      {check.isError ? <DsAlert title={errorText(check.error, t)} tone="danger" /> : null}
      {load.isError ? <LinesRefused baseId={baseId} draftId={draftId} error={load.error} /> : null}
      {save.isError ? (
        <DsAlert title={errorText(save.error, t)} tone="danger">
          {errorCode(save.error) === "knowledge_import_changed" ? t("react.knowledge.import_changed_detail", "Below is what the import would do now. Look at it, and save again if it is right.") : null}
        </DsAlert>
      ) : null}
      {load.isSuccess && !load.data.draft_id ? <DsAlert title={t("react.knowledge.import_nothing", "The knowledge base already says the same. There is nothing to save.")} tone="success" /> : null}
      {original ? (
        <DsAlert title={t("react.knowledge.load_original", "“{name}” is an original document", { name: original })} tone="warning">
          <p>
            {t("react.knowledge.load_original_detail", "Flow Steward does not make cards of it by itself. Give it to your assistant with the request below, and keep it here for the sources of the cards.")}{" "}
            <Link className="fs-link" to={filesPath(baseId)}>{t("react.knowledge.open_documents", "Open Documents")}</Link>
          </p>
        </DsAlert>
      ) : null}
      {described || draftId ? null : (
        <LoadRequest
          detail={t("react.knowledge.load_request_detail", "Attach the price list, contract or scan to ChatGPT or Claude connected to Flow Steward, and send this request. The assistant hands the cards over itself, or gives you the file for this page.")}
          name={base.data.name}
          title={t("react.knowledge.load_by_assistant", "Let your assistant prepare the cards")}
        />
      )}
      {errors.length ? (
        <>
          <DsAlert title={t("react.knowledge.import_errors", "The description has errors, so it cannot be imported yet")} tone="danger">
            {t("react.knowledge.import_errors_detail", "Give this list to the agent that wrote the description, or correct the files, and choose the folder again.")}
          </DsAlert>
          <ProblemTable problems={errors} title={t("react.knowledge.import_error_list", "Errors ({count})", { count: errors.length })} />
        </>
      ) : null}
      {warnings.length ? <ProblemTable problems={warnings} title={t("react.knowledge.import_warnings", "Check these places ({count})", { count: warnings.length })} /> : null}
      {result?.ready ? (
        <>
          {result.upgrade.length ? <ProblemTable problems={result.upgrade} title={t("react.knowledge.import_upgrade", "To add for the newest standard ({count})", { count: result.upgrade.length })} /> : null}
          <section aria-label={t("react.knowledge.system_what", "What was studied")} className="fs-card">
            <div className="fs-card-body"><dl className="fs-kv"><ManifestFacts manifest={result.manifest} /></dl></div>
          </section>
          <Preview result={result} typeName={(type) => names.get(type) ?? type} />
          {result.seen.draft !== "none" ? (
            <DsAlert title={t("react.knowledge.import_replaces", "You have an earlier import that is not published")} tone="warning">
              <p>
                {t("react.knowledge.import_replaces_detail", "The new draft takes its place, with everything you corrected in it.")}{" "}
                <Link className="fs-link" to={draftPath(baseId, result.seen.draft.draft_id)}>{t("react.knowledge.open_draft", "Open the earlier draft")}</Link>
              </p>
            </DsAlert>
          ) : null}
          {result.to_save && chosen ? (
            <div className="fs-knowledge-actions">
              <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} onClick={() => save.mutate({ folder: chosen, seen: result.seen })} type="button">{t("react.knowledge.import_save", "Create a draft")}</Button>
            </div>
          ) : <DsAlert title={t("react.knowledge.import_nothing", "The knowledge base already says the same. There is nothing to save.")} tone="success" />}
        </>
      ) : null}
    </PageContainer>
  );
}
