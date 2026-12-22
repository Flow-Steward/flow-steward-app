import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";

import { DsAlert, DsBadge, DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { FileDropzone } from "@/components/workflow-inputs/file-dropzone";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchBase, importSystem, type FolderProblem, type ImportedCard, type SystemImport } from "@/pages/knowledge-base/api";
import { ManifestFacts } from "@/pages/knowledge-base/card-content";
import { describedTypes } from "@/pages/knowledge-base/standard-model";
import { basePath, draftPath, errorText } from "@/pages/knowledge-base/labels";
import { readArchive, readFolder, type ChosenFolder } from "@/pages/knowledge-base/system-folder";

import "@/pages/knowledge-base/knowledge-base.css";

function ProblemTable({ title, problems }: Readonly<{ title: string; problems: FolderProblem[] }>) {
  const { t } = useI18n();
  const columns: DsTableColumn<FolderProblem>[] = [
    { key: "file", header: t("react.knowledge.file", "File"), cell: (problem) => problem.file || "—" },
    { key: "field", header: t("react.knowledge.field", "Field"), cell: (problem) => problem.field || "—" },
    { key: "reason", header: t("react.knowledge.what_is_wrong", "What is wrong"), cell: (problem) => problem.message },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable ariaLabel={title} columns={columns} rowKey={(problem) => `${problem.file}:${problem.field}:${problem.code}:${problem.message}`} rows={problems} />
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
        <DsTable ariaLabel={t("react.knowledge.cards", "Cards")} columns={columns} rowKey={(card) => card.card_key} rows={result.cards} />
      </article>
    </>
  );
}

/** The folder of a system description becomes a draft. Nothing is saved before it was shown. */
export function KnowledgeSystemImportPage() {
  const { t } = useI18n();
  const { baseId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [chosen, setChosen] = useState<ChosenFolder | null>(null);
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const check = useMutation({
    mutationFn: async (read: Promise<ChosenFolder>) => {
      const next = await read;
      setChosen(next);
      return importSystem(baseId, next.folder, false);
    },
  });
  const save = useMutation({
    mutationFn: () => importSystem(baseId, chosen?.folder ?? {}, true),
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"], refetchType: "none" });
      await navigate(saved.draft_id ? draftPath(baseId, saved.draft_id) : basePath(baseId));
    },
  });
  if (base.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  if (!base.data) return <PageContainer width="wide"><DsAlert title={errorText(base.error, t)} tone="danger" /></PageContainer>;
  const read = (next: Promise<ChosenFolder>) => {
    setChosen(null);
    save.reset();
    check.mutate(next);
  };
  const result = check.isSuccess ? check.data : null;
  const names = new Map(describedTypes(base.data).map((type) => [type.type, type.name]));
  const errors = result?.problems.filter((problem) => problem.level === "error") ?? [];
  const warnings = result?.problems.filter((problem) => problem.level === "warning") ?? [];
  const label = t("react.knowledge.import_choose", "Folder or ZIP file of the description");
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={t("react.knowledge.import_detail", "Choose the folder that the skill “flow-steward-describe-system” wrote. It is checked first, and you see what would change. Nothing is published.")}
        eyebrow={base.data.name}
        title={t("react.knowledge.import_system", "Import a system description")}
      />
      {base.data.system ? (
        <section className="fs-card">
          <div className="fs-card-body">
            <FileDropzone
              ariaLabel={label}
              disabled={check.isPending || save.isPending}
              files={[]}
              hint={t("react.knowledge.import_hint", "A ZIP file, or the folder with system-knowledge.yaml and cards")}
              multiple={false}
              onFiles={([file]) => file && read(readArchive(file))}
              onFolder={(files) => read(readFolder(files))}
            />
            <p aria-live="polite" className="fs-knowledge-meta">
              {check.isPending ? t("react.knowledge.checking", "Checking…") : null}
              {!check.isPending && chosen ? t("react.knowledge.import_chosen", "Chosen: {name}", { name: chosen.name }) : null}
            </p>
          </div>
        </section>
      ) : <DsAlert title={t("react.knowledge.import_other_kind", "This knowledge base does not hold a system description. Create one of the kind “System description”.")} tone="warning" />}
      {check.isError ? <DsAlert title={errorText(check.error, t)} tone="danger" /> : null}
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
          {result.replaces_draft ? (
            <DsAlert title={t("react.knowledge.import_replaces", "You have an earlier import that is not published")} tone="warning">
              <p>
                {t("react.knowledge.import_replaces_detail", "The new draft takes its place, with everything you corrected in it.")}{" "}
                <Link className="fs-link" to={draftPath(baseId, result.replaces_draft)}>{t("react.knowledge.open_draft", "Open the earlier draft")}</Link>
              </p>
            </DsAlert>
          ) : null}
          {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
          {result.to_save ? (
            <div className="fs-knowledge-actions">
              <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} onClick={() => save.mutate()} type="button">{t("react.knowledge.import_save", "Create a draft")}</Button>
            </div>
          ) : <DsAlert title={t("react.knowledge.import_nothing", "The knowledge base already says the same. There is nothing to save.")} tone="success" />}
        </>
      ) : null}
    </PageContainer>
  );
}
