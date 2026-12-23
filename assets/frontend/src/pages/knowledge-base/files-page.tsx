import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link, useParams } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert, DsBadge, DsDialog, DsPageHeader, DsTable, PageContainer, RowActionMenu, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { sizeLabel } from "@/pages/extensions/marketplace-model";
import { deleteFile, fetchBase, fetchFileCards, fetchFiles, setFileAccess, type FileVersion, type KnowledgeFile } from "@/pages/knowledge-base/api";
import { AddFileDialog, FileDialog, OwnCopies, type OpenedFile } from "@/pages/knowledge-base/card-sources";
import { arrivedLabel, audienceLabel, authorName, basePath, cardPath, errorText } from "@/pages/knowledge-base/labels";

import "@/pages/knowledge-base/knowledge-base.css";

/** The cards made from a document; those of an earlier version may need an update. */
function FileCardsDialog({ baseId, file, onClose }: Readonly<{ baseId: string; file: KnowledgeFile; onClose: () => void }>) {
  const { t } = useI18n();
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "files", file.file_id, "cards"], queryFn: () => fetchFileCards(baseId, file.file_id) });
  return (
    <DsDialog description={t("react.knowledge.file_cards_detail", "Cards of an earlier version may need an update. An assistant can read the newest version and prepare a draft.")} eyebrow={file.name} onClose={onClose} open title={t("react.knowledge.file_cards", "Cards made from this document")}>
      {query.isError ? <DsAlert title={errorText(query.error, t)} tone="danger" /> : null}
      <ul className="fs-knowledge-rows">
        {(query.data?.cards ?? []).map((card) => (
          <li key={card.card_id}>
            {card.published ? <Link className="fs-link" to={cardPath(baseId, card.card_id)}>{card.title}</Link> : card.title}
            {` · ${t("react.knowledge.source_version", "version {number}", { number: card.version })} `}
            {card.newer_version ? <DsBadge tone="orange">{t("react.knowledge.source_newer", "Version {number} exists", { number: card.newer_version })}</DsBadge> : null}
          </li>
        ))}
      </ul>
    </DsDialog>
  );
}

type Row = { file: KnowledgeFile; version: FileVersion };
type Asked = { action: "version" | "cards" | "delete" | "open"; file: KnowledgeFile } | null;

/** The original documents of one base with all kept versions. */
export function KnowledgeFilesPage() {
  const { t } = useI18n();
  const { baseId = "" } = useParams();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const permissions = usePermissions();
  const manager = permissions.has("knowledge.manage");
  const [menu, setMenu] = useState("");
  const [adding, setAdding] = useState(false);
  const [asked, setAsked] = useState<Asked>(null);
  const [opened, setOpened] = useState<OpenedFile | null>(null);
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "files"], queryFn: () => fetchFiles(baseId), retry: false });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  const access = useMutation({
    mutationFn: (file: KnowledgeFile) => setFileAccess(baseId, file.file_id, !file.admins_only),
    onSuccess: async () => {
      setAsked(null);
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (file: KnowledgeFile) => deleteFile(baseId, file.file_id, file.latest_version),
    onSuccess: async () => {
      setAsked(null);
      await refresh();
    },
  });
  if (base.isPending || query.isPending) return <PageLoadingState label={t("react.knowledge.loading_files", "Opening the documents")} />;
  if (!base.data || !query.data) {
    return <PageContainer width="wide"><DsAlert title={errorText(base.error ?? query.error, t)} tone="danger" /></PageContainer>;
  }
  const view = query.data;
  const writable = base.data.status === "active" && !base.data.read_only && permissions.has("knowledge.draft");
  const rows: Row[] = view.files.flatMap((file) => file.versions.map((version) => ({ file, version })));
  const isLatest = ({ file, version }: Row) => version.version === file.latest_version;
  const choose = (action: () => void) => () => {
    setMenu("");
    action();
  };
  const size = view.size_bytes;
  const columns: DsTableColumn<Row>[] = [
    {
      key: "name",
      header: t("react.knowledge.document", "Document"),
      cell: ({ file, version }) => {
        const open = () => setOpened({ file_id: file.file_id, name: version.file_name, version: version.version, latest_version: file.latest_version, content_type: version.content_type, size_bytes: version.size_bytes });
        return (
          <span className="fs-knowledge-badges">
            {file.can_open ? <button className="fs-link text-left" onClick={open} type="button">{version.file_name}</button> : version.file_name}
            {file.admins_only && version.version === file.latest_version ? <DsBadge>{t("react.knowledge.admins_only", "Administrators only")}</DsBadge> : null}
          </span>
        );
      },
    },
    { key: "version", header: t("react.knowledge.version_short", "Version"), cell: (row) => (isLatest(row) ? row.version.version : t("react.knowledge.version_earlier", "{number}, earlier", { number: row.version.version })) },
    { key: "cards", header: t("react.knowledge.cards", "Cards"), align: "right", cell: ({ version }) => version.card_count },
    { key: "size", header: t("react.knowledge.size", "Size"), align: "right", cell: ({ version }) => sizeLabel(version.size_bytes, t) },
    { key: "date", header: t("react.knowledge.document_day", "Dated"), cell: ({ version }) => (version.document_date ? formatCalendarDay(version.document_date) : "—") },
    {
      key: "added",
      header: t("react.knowledge.added_on", "Added"),
      cell: ({ version }) => (
        <span>
          {`${formatUserDateTime(version.added_at, timezone)} · ${authorName(version.added_by, t)} · `}
          {version.job_id ? <Link className="fs-link" to={`/jobs/${encodeURIComponent(version.job_id)}`}>{arrivedLabel(version.arrived_via, t)}</Link> : arrivedLabel(version.arrived_via, t)}
        </span>
      ),
    },
    {
      key: "removal",
      header: t("react.knowledge.kept", "Kept"),
      cell: ({ version }) => (version.removed_after ? t("react.knowledge.unused_until", "Not used, removed after {date}", { date: formatUserDateTime(version.removed_after, timezone) }) : t("react.knowledge.in_use", "In use")),
    },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (row) => {
        const { file } = row;
        if (!isLatest(row)) return null;
        return (
          <RowActionMenu label={t("react.knowledge.file_actions", "Actions for {name}", { name: file.name })} onOpenChange={(open) => setMenu(open ? file.file_id : "")} open={menu === file.file_id}>
            <div className="fs-row-menu-group">
              <button onClick={choose(() => setAsked({ action: "cards", file }))} role="menuitem" type="button">{t("react.knowledge.file_cards", "Cards made from this document")}</button>
              {writable && view.can_add_version ? <button onClick={choose(() => setAsked({ action: "version", file }))} role="menuitem" type="button">{t("react.knowledge.add_version", "Add a newer version")}</button> : null}
              {manager ? (
                <button onClick={choose(() => (file.admins_only ? setAsked({ action: "open", file }) : access.mutate(file)))} role="menuitem" type="button">
                  {file.admins_only ? t("react.knowledge.file_open_to_readers", "Let all readers open it") : t("react.knowledge.file_only_admins", "Let only administrators open it")}
                </button>
              ) : null}
              {manager ? <button className="danger" onClick={choose(() => setAsked({ action: "delete", file }))} role="menuitem" type="button">{t("react.knowledge.delete", "Delete")}</button> : null}
            </div>
          </RowActionMenu>
        );
      },
    },
  ];
  const title = t("react.knowledge.documents", "Documents");
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <span className="fs-knowledge-actions">
            <Button asChild variant="secondary"><Link to={basePath(baseId)}>{t("react.knowledge.back_to_cards", "Open the cards")}</Link></Button>
            {writable ? <Button onClick={() => setAdding(true)} type="button"><Plus aria-hidden="true" />{t("react.knowledge.add_file", "Add a document")}</Button> : null}
          </span>
        }
        description={t("react.knowledge.files_detail", "The originals the cards were made from. A version is kept while a card, one of its kept versions or a draft refers to it. A document no card ever used is removed after {days} days.", { days: view.unused_days })}
        eyebrow={base.data.name}
        title={title}
      />
      {access.isError && asked?.action !== "open" ? <DsAlert title={errorText(access.error, t)} tone="danger" /> : null}
      {size && rows.length ? (
        <p>
          {t("react.knowledge.files_size", "They take {total}: earlier versions {earlier}, not used {unused}.", {
            total: sizeLabel(size.total, t) || "0 B",
            earlier: sizeLabel(size.earlier_versions, t) || "0 B",
            unused: sizeLabel(size.unused, t) || "0 B",
          })}
        </p>
      ) : null}
      {view.own_copies ? <OwnCopies /> : null}
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        <DsTable
          ariaLabel={title}
          columns={columns}
          rowKey={({ file, version }) => `${file.file_id}:${version.version}`}
          rows={rows}
          state={rows.length ? null : (
            <div className="fs-table-state">
              <strong>{t("react.knowledge.no_files", "No documents yet")}</strong>
              <span>{t("react.knowledge.no_files_detail", "Add one here or on a card. An assistant and a workflow add theirs together with the cards.")}</span>
            </div>
          )}
        />
      </article>
      {adding ? <AddFileDialog audience={base.data.audience} baseId={baseId} manager={manager} onAdded={() => setAdding(false)} onClose={() => setAdding(false)} /> : null}
      {asked?.action === "version" ? <AddFileDialog audience={base.data.audience} baseId={baseId} manager={manager} onAdded={() => setAsked(null)} onClose={() => setAsked(null)} target={asked.file} /> : null}
      {asked?.action === "cards" ? <FileCardsDialog baseId={baseId} file={asked.file} onClose={() => setAsked(null)} /> : null}
      {opened ? <FileDialog baseId={baseId} file={opened} onClose={() => setOpened(null)} /> : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.file_open_to_readers", "Let all readers open it")}
        confirmTone="primary"
        consequence={t("react.knowledge.file_open_consequence", "Everybody who can read this knowledge base will be able to open every version of the document. Who can read it now: {audience}.", { audience: audienceLabel(base.data.audience, t) })}
        error={access.isError ? errorText(access.error, t) : ""}
        eyebrow={base.data.name}
        irreversible={false}
        onCancel={() => setAsked(null)}
        onConfirm={() => asked && access.mutate(asked.file)}
        open={asked?.action === "open"}
        pending={access.isPending}
        pendingLabel={t("react.knowledge.saving", "Saving…")}
        title={t("react.knowledge.file_open_question", "Let all readers open “{name}”?", { name: asked?.file.name ?? "" })}
      >
        <p>{t("react.knowledge.file_open_detail", "A document often holds more than its cards, for example a purchase price.")}</p>
      </ConfirmActionDialog>
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.delete_file", "Delete document")}
        consequence={t("react.knowledge.delete_file_consequence", "All its versions are removed. {count} cards were made from it: they stay and say that the document was removed.", { count: asked?.file.card_count ?? 0 })}
        error={remove.isError ? errorText(remove.error, t) : ""}
        eyebrow={base.data.name}
        onCancel={() => setAsked(null)}
        onConfirm={() => asked && remove.mutate(asked.file)}
        open={asked?.action === "delete"}
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.deleting", "Deleting…")}
        title={t("react.knowledge.delete_file_question", "Delete “{name}”?", { name: asked?.file.name ?? "" })}
      />
    </PageContainer>
  );
}
