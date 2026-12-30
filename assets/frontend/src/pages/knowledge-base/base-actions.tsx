import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert, DsDialog, DsSelect, RowActionMenu } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  archiveBase,
  deleteBase,
  exportUrl,
  fetchBases,
  transferCards,
  type KnowledgeBaseDetail,
  type Person,
} from "@/pages/knowledge-base/api";
import { BaseFormDialog } from "@/pages/knowledge-base/base-form-dialog";
import { errorText, importPath } from "@/pages/knowledge-base/labels";

type Open = "settings" | "transfer" | "archive" | "delete" | null;

function TransferDialog({ base, people, onClose, onDone }: Readonly<{ base: KnowledgeBaseDetail; people: Person[]; onClose: () => void; onDone: (count: number) => void }>) {
  const { t } = useI18n();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const transfer = useMutation({ mutationFn: () => transferCards(base.id, from, to), onSuccess: (result) => onDone(result.transferred) });
  const options = people.map((person) => ({ value: person.id, label: person.name || person.username }));
  const fromLabel = t("react.knowledge.transfer_from", "Cards of");
  const toLabel = t("react.knowledge.transfer_to", "New responsible person");
  return (
    <DsDialog
      busy={transfer.isPending}
      description={t("react.knowledge.transfer_detail", "All cards of one person in this base get a new responsible person. The text does not change.")}
      eyebrow={t("react.knowledge.title", "Knowledge Base")}
      footer={
        <>
          <Button onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
          <Button busy={transfer.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} disabled={!to || from === to} onClick={() => transfer.mutate()} type="button">
            {t("react.knowledge.transfer", "Hand over cards")}
          </Button>
        </>
      }
      onClose={onClose}
      open
      title={t("react.knowledge.transfer", "Hand over cards")}
    >
      <div className="fs-form-grid">
        <div className="fs-field">
          <span className="fs-field-label">{fromLabel}</span>
          <DsSelect ariaLabel={fromLabel} onChange={setFrom} options={[{ value: "", label: t("react.knowledge.transfer_unassigned", "Nobody (cards without a responsible person)") }, ...options]} searchable value={from} />
        </div>
        <div className="fs-field">
          <span className="fs-field-label">{toLabel}</span>
          <DsSelect ariaLabel={toLabel} onChange={setTo} options={options} searchable value={to} />
        </div>
      </div>
      {transfer.isError ? <DsAlert title={errorText(transfer.error, t)} tone="danger" /> : null}
    </DsDialog>
  );
}

/** Settings, export, archive and removal of one base. */
export function BaseActions({ base, manager, writable, onDone }: Readonly<{ base: KnowledgeBaseDetail; manager: boolean; writable: boolean; onDone: (message: string) => void }>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [menu, setMenu] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  const settings = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(), enabled: manager });
  const archived = base.status === "archived";
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  const archive = useMutation({
    mutationFn: () => archiveBase(base.id, !archived),
    onSuccess: async () => {
      setOpen(null);
      onDone(archived ? t("react.knowledge.unarchived", "The knowledge base is available again.") : "");
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: () => deleteBase(base.id),
    onSuccess: async () => {
      await navigate("/knowledge");
      await refresh();
    },
  });
  const item = (label: string, action: Open, danger = false) => (
    <button
      className={danger ? "danger" : undefined}
      onClick={() => {
        setMenu(false);
        setOpen(action);
        if (settings.isError) ignoreAsyncResult(settings.refetch());
      }}
      role="menuitem"
      type="button"
    >
      {label}
    </button>
  );
  const eyebrow = t("react.knowledge.title", "Knowledge Base");
  return (
    <>
      <RowActionMenu label={t("react.knowledge.base_actions", "Actions for {name}", { name: base.name })} onOpenChange={setMenu} open={menu}>
        {archived ? null : (
          <div className="fs-row-menu-group">
            <a download href={exportUrl(base.id, "csv")} role="menuitem">{t("react.knowledge.export_csv", "Export as CSV")}</a>
            <a download href={exportUrl(base.id, "markdown")} role="menuitem">{t("react.knowledge.export_markdown", "Export as Markdown")}</a>
            {base.system?.manifest ? <a download href={exportUrl(base.id, "folder")} role="menuitem">{t("react.knowledge.export_folder", "Export as a folder")}</a> : null}
            {base.system && writable ? <Link role="menuitem" to={importPath(base.id)}>{t("react.knowledge.import_folder", "Import a folder")}</Link> : null}
            {!base.system && writable ? <Link role="menuitem" to={importPath(base.id)}>{t("react.knowledge.load_file", "Load a file")}</Link> : null}
          </div>
        )}
        {manager ? (
          <div className="fs-row-menu-group">
            {archived ? null : item(t("react.knowledge.base_settings", "Knowledge base settings"), "settings")}
            {archived || base.read_only ? null : item(t("react.knowledge.transfer", "Hand over cards"), "transfer")}
            {archived && !base.read_only ? item(t("react.knowledge.unarchive", "Bring back from archive"), "archive") : null}
            {base.read_only ? null : item(t("react.knowledge.delete", "Delete"), "delete", true)}
          </div>
        ) : null}
      </RowActionMenu>
      {(open === "settings" || open === "transfer") && settings.isError ? (
        <DsDialog
          description={base.name}
          eyebrow={eyebrow}
          footer={<Button onClick={() => setOpen(null)} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>}
          onClose={() => setOpen(null)}
          open
          title={open === "settings" ? t("react.knowledge.base_settings", "Knowledge base settings") : t("react.knowledge.transfer", "Hand over cards")}
        >
          <DsAlert title={errorText(settings.error, t)} tone="danger" />
        </DsDialog>
      ) : null}
      {(open === "settings" || (open === "archive" && !archived)) && settings.data ? (
        <BaseFormDialog
          asking={open === "archive"}
          base={base}
          onArchive={base.read_only ? undefined : () => setOpen("archive")}
          onClose={() => setOpen(null)}
          onSaved={() => {
            setOpen(null);
            onDone(t("react.knowledge.settings_saved", "Settings saved."));
          }}
          people={settings.data.people}
          places={settings.data.places}
          search={settings.data.search}
        />
      ) : null}
      {open === "transfer" && settings.data ? (
        <TransferDialog
          base={base}
          onClose={() => setOpen(null)}
          onDone={(count) => {
            setOpen(null);
            onDone(t("react.knowledge.transferred", "Cards handed over: {count}.", { count }));
            ignoreAsyncResult(refresh());
          }}
          people={settings.data.people}
        />
      ) : null}
      <ConfirmActionDialog
        confirmLabel={archived ? t("react.knowledge.unarchive", "Bring back from archive") : t("react.knowledge.archive", "Archive")}
        confirmTone="primary"
        consequence={
          archived
            ? t("react.knowledge.unarchive_consequence", "The same people can find and read its cards again.")
            : t("react.knowledge.archive_consequence", "Its cards disappear from search and from ChatGPT and Claude at once. You can bring the base back later.")
        }
        error={archive.isError ? errorText(archive.error, t) : ""}
        eyebrow={eyebrow}
        irreversible={false}
        onCancel={() => setOpen(archived ? null : "settings")}
        onConfirm={() => archive.mutate()}
        open={open === "archive"}
        pending={archive.isPending}
        pendingLabel={t("react.knowledge.saving", "Saving…")}
        title={archived ? t("react.knowledge.unarchive_question", "Bring “{name}” back?", { name: base.name }) : t("react.knowledge.archive_question", "Archive “{name}”?", { name: base.name })}
      />
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.move_to_trash", "Move to Trash")}
        consequence={t("react.knowledge.trash_base_consequence", "It goes to Trash with everything in it (published cards: {count}). Search, ChatGPT, Claude, workflows and websites stop using it at once.", { count: base.card_count })}
        error={remove.isError ? errorText(remove.error, t) : ""}
        eyebrow={eyebrow}
        irreversible={false}
        onCancel={() => setOpen(null)}
        onConfirm={() => remove.mutate()}
        open={open === "delete"}
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.deleting", "Deleting…")}
        title={t("react.knowledge.delete_base_question", "Delete “{name}”?", { name: base.name })}
      >
        <p>{t("react.knowledge.trash_detail", "An administrator can restore it from Trash as it was, or erase it for good. What stays in Trash too long is erased by itself.")}</p>
      </ConfirmActionDialog>
    </>
  );
}
