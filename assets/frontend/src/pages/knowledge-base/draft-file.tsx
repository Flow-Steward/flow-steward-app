import { useMutation } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsTable, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { leaveOutLines, type CardType, type Draft, type FieldProblem, type FileBatch, type FileLine } from "@/pages/knowledge-base/api";
import { errorText, importPath, valueProblemText } from "@/pages/knowledge-base/labels";
import { useTableRows } from "@/pages/knowledge-base/table-rows";

/** The lines that are not cards yet. Nothing is published before each is corrected or left out. */
function WrongLines({ draft, lines, onChanged, types }: Readonly<{ draft: Draft; lines: FileLine[]; onChanged: () => Promise<unknown>; types: CardType[] }>) {
  const { t } = useI18n();
  const paged = useTableRows(lines, draft.id);
  const reason = (problem: FieldProblem) => {
    const name = problem.path.replace(/^fields\./, "");
    const field = name === problem.path ? undefined : types.flatMap((type) => type.fields).find((item) => item.key === name);
    const text = valueProblemText(field, problem, t);
    // The key of a card is no field a person filled in.
    return name === "card_key" ? text : `${field?.label ?? name}: ${text}`;
  };
  const leaveOut = useMutation({ mutationFn: (numbers: number[]) => leaveOutLines(draft.base_id, draft.id, draft.revision, numbers), onSuccess: onChanged });
  const title = t("react.knowledge.file_errors", "Lines of the file with errors ({count})", { count: lines.length });
  const columns: DsTableColumn<FileLine>[] = [
    { key: "line", header: t("react.knowledge.file_line", "Line"), align: "right", cell: (row) => row.line },
    { key: "card", header: t("react.knowledge.card", "Card"), cell: (row) => <>{row.title || "—"}<div className="fs-knowledge-meta">{row.card_key}</div></> },
    {
      key: "reason",
      header: t("react.knowledge.what_is_wrong", "What is wrong"),
      cell: (row) => row.errors.map((error) => <div key={`${error.path}:${error.code}`}>{reason(error)}</div>),
    },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (row) => (
        <Button aria-label={t("react.knowledge.leave_out_line", "Leave out line {line}", { line: row.line })} disabled={leaveOut.isPending} onClick={() => leaveOut.mutate([row.line])} size="sm" type="button" variant="ghost">
          {t("react.knowledge.leave_out", "Leave out")}
        </Button>
      ),
    },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{t("react.knowledge.file_errors_detail", "The file is published as a whole, so these lines wait for a decision. Your assistant can read this list and send the corrected lines to the same draft.")}</p>
      </header>
      <DsTable ariaLabel={title} columns={columns} rowKey={(row) => String(row.line)} rows={paged.items} />
      {paged.footerWhenLong}
      {leaveOut.isError ? <DsAlert title={errorText(leaveOut.error, t)} tone="danger" /> : null}
      <footer className="fs-card-footer fs-knowledge-actions">
        <Button asChild variant="secondary"><Link to={importPath(draft.base_id, draft)}>{t("react.knowledge.load_corrected", "Load corrected lines")}</Link></Button>
        <Button busy={leaveOut.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} onClick={() => leaveOut.mutate(lines.map((row) => row.line))} type="button" variant="ghost">
          {t("react.knowledge.leave_out_all", "Leave out all")}
        </Button>
      </footer>
    </article>
  );
}

/** What the file does to the base, before the cards themselves. */
export function DraftFile({ batch, draft, onChanged, types }: Readonly<{ batch: FileBatch; draft: Draft; onChanged: () => Promise<unknown>; types: CardType[] }>) {
  const { t } = useI18n();
  const shown = batch.missing.map((card) => card.title).join(", ");
  return (
    <>
      {batch.older_cards ? (
        <DsAlert title={t("react.knowledge.file_older", "The file is from {date}, and cards were changed after that: {count}", { date: formatCalendarDay(batch.exported_on), count: batch.older_cards })} tone="warning">
          {t("react.knowledge.file_older_detail", "Compare these cards. Publishing brings back the older values.")}
        </DsAlert>
      ) : null}
      {batch.missing_count ? (
        <DsAlert title={t("react.knowledge.file_missing", "Published cards that are not in the file: {count}", { count: batch.missing_count })}>
          {t("react.knowledge.file_missing_detail", "They stay as they are, nothing is deleted. {names}", { names: batch.missing_count > batch.missing.length ? `${shown}…` : shown })}
        </DsAlert>
      ) : null}
      {batch.problems.length ? <WrongLines draft={draft} lines={batch.problems} onChanged={onChanged} types={types} /> : null}
    </>
  );
}
