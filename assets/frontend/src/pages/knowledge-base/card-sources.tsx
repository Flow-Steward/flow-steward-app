import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { DsAlert, DsBadge, DsCheckbox, DsDialog, DsRadio } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { FileDropzone } from "@/components/workflow-inputs/file-dropzone";
import { useUploadLimitsHint } from "@/components/workflow-inputs/file-dropzone-support";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { isHttpError } from "@/lib/http/errors";
import { JobFileItem } from "@/pages/jobs/detail/job-detail-file-preview";
import { addFile, fileUrl, type Audience, type Source, type StoredFile } from "@/pages/knowledge-base/api";
import { arrivedLabel, authorName, errorCode, errorText, sourcePlace } from "@/pages/knowledge-base/labels";
import { payloadValue } from "@/pages/operator/run-errors";

/** Where an administrator reads how to copy the files of a storage on this server. */
const COPIES_GUIDE = "https://github.com/Flow-Steward/flow-steward-app/blob/main/docs/GUIDE.md#backing-up-stored-files";

/** Files kept on this server: nobody else copies them. */
export function OwnCopies() {
  const { t } = useI18n();
  return (
    <DsAlert title={t("react.knowledge.own_copies", "Files are stored on this server")}>
      <p>
        {t("react.knowledge.own_copies_detail", "A backup of Flow Steward copies the database, not the files. Set up a separate copy of the files.")}{" "}
        <a className="fs-link" href={COPIES_GUIDE} rel="noreferrer noopener" target="_blank">{t("react.knowledge.own_copies_link", "How to do it")}</a>
      </p>
    </DsAlert>
  );
}

export type OpenedFile = { file_id: string; name: string; version: number; latest_version: number; content_type: string; size_bytes: number; page?: number; place?: string };

/** One version of a document, shown in the page, with a way to its newest version. */
export function FileDialog({ baseId, file, onClose }: Readonly<{ baseId: string; file: OpenedFile; onClose: () => void }>) {
  const { t } = useI18n();
  const place = file.place ?? t("react.knowledge.source_version", "version {number}", { number: file.version });
  return (
    <DsDialog description={place} eyebrow={t("react.knowledge.document", "Document")} onClose={onClose} open title={file.name} variant="catalog">
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <JobFileItem
          file={{ filename: file.name, content_type: file.content_type, size_bytes: file.size_bytes, download_url: fileUrl(baseId, file.file_id, file.version) }}
          page={file.page}
          startOpen
        />
      </div>
    </DsDialog>
  );
}

/** One source: a link, a name, or a document of the base with its version and place. */
function CardSource({ baseId, source, onOpen }: Readonly<{ baseId: string; source: Source; onOpen: (file: OpenedFile) => void }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  if (!source.file_id) {
    return <div>{source.url ? <a className="fs-link" href={source.url} rel="noreferrer noopener" target="_blank">{source.title || source.url}</a> : source.title}</div>;
  }
  const place = sourcePlace(source, t);
  const version = source.version ?? 1;
  const latest = source.latest_version ?? version;
  const open = (number: number) => () =>
    onOpen({
      file_id: source.file_id ?? "",
      name: source.title,
      version: number,
      latest_version: latest,
      content_type: source.content_type ?? "",
      size_bytes: number === version ? source.size_bytes ?? 0 : 0,
      page: source.page,
      place: number === version ? place : undefined,
    });
  return (
    <div className="fs-knowledge-source" data-base={baseId}>
      {source.can_open ? <button className="fs-link" onClick={open(version)} type="button">{source.title}</button> : <span>{source.title}</span>}
      <span>{place}</span>
      {source.added_by && source.added_at ? (
        <span className="fs-field-helper">
          {t("react.knowledge.source_added", "Added by {name}, {date}, {way}", { name: authorName(source.added_by, t), date: formatUserDateTime(source.added_at, timezone), way: arrivedLabel(source.arrived_via ?? "", t) })}
        </span>
      ) : null}
      {source.removed ? <DsBadge tone="orange">{t("react.knowledge.source_removed", "The document was removed")}</DsBadge> : null}
      {source.admins_only && !source.removed ? <DsBadge>{t("react.knowledge.source_admins", "Opened only by administrators")}</DsBadge> : null}
      {latest > version ? (
        <span>
          <DsBadge tone="orange">{t("react.knowledge.source_newer", "Version {number} exists", { number: latest })}</DsBadge>{" "}
          {source.can_open ? <button className="fs-link" onClick={open(latest)} type="button">{t("react.knowledge.source_open_newer", "Open it")}</button> : null}
        </span>
      ) : null}
    </div>
  );
}

export function CardSources({ baseId, sources }: Readonly<{ baseId: string; sources: Source[] }>) {
  const [opened, setOpened] = useState<OpenedFile | null>(null);
  return (
    <div className="fs-knowledge-rows">
      {sources.map((source, index) => <CardSource baseId={baseId} key={`${source.file_id ?? source.url}${source.title}${index}`} onOpen={setOpened} source={source} />)}
      {opened ? <FileDialog baseId={baseId} file={opened} onClose={() => setOpened(null)} /> : null}
    </div>
  );
}

type SameName = { file_id: string; name: string; can_add_version: boolean };

function sameNameOf(error: unknown): SameName | null {
  if (errorCode(error) !== "knowledge_file_name_exists" || !isHttpError(error)) return null;
  return {
    file_id: String(payloadValue(error.payload, "file_id") ?? ""),
    name: String(payloadValue(error.payload, "name") ?? ""),
    can_add_version: payloadValue(error.payload, "can_add_version") === true,
  };
}

/** Who can open the document the base already had. */
function presentAccess(file: StoredFile, t: ReturnType<typeof useI18n>["t"]): string {
  if (file.closed_now) return t("react.knowledge.file_present_closed", "It was open to every reader. Now only administrators can open it.");
  if (file.admins_only) return t("react.knowledge.file_present_admins", "Only administrators can open it.");
  return t("react.knowledge.file_present_open", "Everybody who reads this base can open it.");
}

/** Adds a document to the base, or a newer version of the one named in `target`. The same
 * name with other content is asked about, never guessed. */
export function AddFileDialog({ baseId, audience, manager, target, onClose, onAdded }: Readonly<{
  baseId: string;
  audience: Audience;
  manager: boolean;
  target?: { file_id: string; name: string; admins_only: boolean };
  onClose: () => void;
  onAdded: (file: StoredFile) => void;
}>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const hint = useUploadLimitsHint(false);
  const [files, setFiles] = useState<File[]>([]);
  const [adminsOnly, setAdminsOnly] = useState(false);
  const [date, setDate] = useState("");
  const [choice, setChoice] = useState<"version" | "separate" | "">("");
  const [present, setPresent] = useState<StoredFile | null>(null);
  const add = useMutation({
    mutationFn: (same: SameName | null) =>
      addFile(baseId, {
        file: files[0],
        fileId: target?.file_id ?? (choice === "version" ? same?.file_id : ""),
        separate: choice === "separate",
        adminsOnly,
        documentDate: date,
      }),
    onSuccess: async (file) => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"], refetchType: "active", predicate: (query) => !query.queryKey.includes("draft") });
      if (file.repeated) setPresent(file);
      else onAdded(file);
    },
  });
  const same = sameNameOf(add.error);
  const pick = (chosen: File[]) => {
    setFiles(chosen);
    setChoice("");
    add.reset();
  };
  const title = target ? t("react.knowledge.add_version", "Add a newer version") : t("react.knowledge.add_file", "Add a document");
  if (present) {
    const proceed = () => onAdded(present);
    return (
      <DsDialog
        description={t("react.knowledge.file_present_detail", "It is “{name}”, version {number}. It was not stored again.", { name: present.name, number: present.version })}
        eyebrow={target?.name ?? t("react.knowledge.documents", "Documents")}
        footer={<Button onClick={proceed} type="button">{t("react.knowledge.file_present_ok", "Continue")}</Button>}
        onClose={proceed}
        open
        title={title}
      >
        <DsAlert title={t("react.knowledge.file_present", "This base already has this document")}>
          <p>{presentAccess(present, t)}</p>
        </DsAlert>
      </DsDialog>
    );
  }
  return (
    <DsDialog
      busy={add.isPending}
      description={target ? t("react.knowledge.add_version_detail", "The earlier version stays. Cards made from it are marked and do not change by themselves.") : t("react.knowledge.add_file_detail", "The original a card was made from: a price list, a datasheet, a contract. One document can serve many cards.")}
      eyebrow={target?.name ?? t("react.knowledge.documents", "Documents")}
      footer={
        <>
          <Button disabled={add.isPending} onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
          <Button busy={add.isPending} busyLabel={t("react.knowledge.uploading", "Uploading…")} disabled={!files.length || (Boolean(same) && !choice)} onClick={() => add.mutate(same)} type="button">{t("react.knowledge.upload", "Upload")}</Button>
        </>
      }
      onClose={onClose}
      open
      title={title}
    >
      <div className="fs-dialog-form">
        <FileDropzone ariaLabel={title} disabled={add.isPending} files={files} hint={hint} multiple={false} onFiles={pick} />
        {same ? (
          <DsAlert title={t("react.knowledge.same_name", "This base already has “{name}” with other content", { name: same.name })} tone="warning">
            <div className="fs-knowledge-rows">
              <DsRadio checked={choice === "version"} disabled={!same.can_add_version} name="same-name" onChange={() => setChoice("version")} value="version">
                {same.can_add_version ? t("react.knowledge.same_name_version", "It is a newer version of that document") : t("react.knowledge.same_name_version_admin", "It is a newer version of that document (only an administrator adds it)")}
              </DsRadio>
              <DsRadio checked={choice === "separate"} name="same-name" onChange={() => setChoice("separate")} value="separate">{t("react.knowledge.same_name_other", "It is another document")}</DsRadio>
            </div>
          </DsAlert>
        ) : null}
        <label className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.document_date", "Date of the document, if it has one")}</span>
          <input className="fs-input" onChange={(event) => setDate(event.target.value)} type="date" value={date} />
        </label>
        {target?.admins_only ? null : (
          <DsCheckbox checked={adminsOnly} onChange={setAdminsOnly}>
            <span><strong>{t("react.knowledge.admins_only", "Administrators only")}</strong>: {t("react.knowledge.admins_only_detail", "others see its name and the page, but cannot open it.")}</span>
          </DsCheckbox>
        )}
        {adminsOnly || target?.admins_only || audience === "administrators" ? null : (
          <DsAlert title={t("react.knowledge.file_is_open", "Everybody who reads this base can open the document")} tone="warning">
            <p>{t("react.knowledge.file_is_open_detail", "A document often holds more than its card, for example a purchase price. Check it before you upload.")}</p>
          </DsAlert>
        )}
        {adminsOnly && !manager ? <p className="fs-field-helper">{t("react.knowledge.admins_only_you", "You will not be able to open it yourself.")}</p> : null}
        {add.isError && !same ? <DsAlert title={errorText(add.error, t)} tone="danger" /> : null}
      </div>
    </DsDialog>
  );
}
