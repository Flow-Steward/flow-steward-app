import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsDialog, DsRadio, DsSelect, OptionalLabel, RequiredLabel } from "@/components/shared/design-system";
import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { sizeLabel } from "@/pages/extensions/marketplace-model";
import { createBase, fetchFiles, fetchSites, updateBase, type Audience, type BaseKind, type BaseStructure, type BelongsTo, type KnowledgeBase, type Person, type Places, type SearchState } from "@/pages/knowledge-base/api";
import { OwnCopies } from "@/pages/knowledge-base/card-sources";
import { AUDIENCES, BASE_KINDS, BELONGS_TO, audienceLabel, baseKindLabel, belongsToLabel, errorText, filesPath, languageLabel } from "@/pages/knowledge-base/labels";
import { useSearchLimits } from "@/pages/knowledge-base/use-search-limits";
import { useWorkflowAccess } from "@/pages/knowledge-base/use-workflow-access";
import { SearchLimits } from "@/pages/knowledge-base/search-settings";
import { PackageSelection } from "@/pages/knowledge-base/package-selection";
import { WorkflowAccessFields } from "@/pages/knowledge-base/workflow-access";

const FORM_ID = "knowledge-base-form";
/** Documents a question names; the rest are counted. */
const NAMED_DOCUMENTS = 5;

/** Create a base, or change its settings. */
export function BaseFormDialog({
  base,
  people,
  places,
  search,
  asking = false,
  onArchive,
  onClose,
  onSaved,
}: Readonly<{
  /** The base to change; without it the dialog creates one. */
  base?: KnowledgeBase;
  people: Person[];
  places: Places;
  search: SearchState;
  /** Another question stands in front; what was typed here stays. */
  asking?: boolean;
  onArchive?: () => void;
  onClose: () => void;
  onSaved: (base: KnowledgeBase) => void;
}>) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const limits = useSearchLimits(base);
  const workflows = useWorkflowAccess(base);
  const [name, setName] = useState(base?.name ?? "");
  const [description, setDescription] = useState(base?.description ?? "");
  const [language, setLanguage] = useState(base?.language ?? (search.languages.includes(locale) ? locale : "en"));
  const [audience, setAudience] = useState<Audience>(base?.audience ?? "administrators");
  const [kind, setKind] = useState<BaseKind>(base?.kind ?? "general");
  const [belongsTo, setBelongsTo] = useState<BelongsTo>(base?.belongs_to ?? "company");
  const [place, setPlace] = useState(base?.place_id ?? "");
  const [owner, setOwner] = useState(base?.owner_user_id ?? "");
  const [structure, setStructure] = useState<BaseStructure | null>(null);
  const own = !base?.read_only;
  const [confirmOpening, setConfirmOpening] = useState(false);
  const files = useQuery({ queryKey: ["knowledge", "base", base?.id, "files"], queryFn: () => fetchFiles(base?.id ?? ""), enabled: Boolean(base) });
  const sites = useQuery({ queryKey: ["knowledge", "sites"], queryFn: fetchSites, enabled: Boolean(base) });
  const readers = (sites.data?.sites ?? []).filter((site) => !site.internal && site.bases.some((item) => item.id === base?.id)).map((site) => site.name);
  const save = useMutation({
    mutationFn: () => {
      const moved = belongsTo !== (base?.belongs_to ?? "company") || place !== (base?.place_id ?? "");
      const values = {
        // What a publisher wrote about its base is not ours to change.
        ...(base?.read_only ? {} : { name, description, kind, language }),
        ...(structure ? { template: { extension_id: structure.extension_id, template_id: structure.template_id } } : {}),
        ...limits.patch,
        ...workflows.patch,
        audience,
        // A base whose place was deleted keeps saying so until another one is chosen.
        ...(moved ? { belongs_to: belongsTo, ...(belongsTo === "company" ? {} : { [`${belongsTo}_id`]: place }) } : {}),
        ...(owner ? { owner_user_id: owner } : {}),
      };
      return base ? updateBase(base.id, values) : createBase(values);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      onSaved(saved);
    },
    onSettled: () => setConfirmOpening(false),
  });
  const placeChosen = belongsTo === "company" || Boolean(place) || (base?.belongs_to === belongsTo && !base.place_id);
  const ready = Boolean(name.trim()) && placeChosen && limits.valid;
  const kindDetails: Record<BaseKind, string> = {
    general: t("react.knowledge.kind_general_detail", "prices, rules, services and terms. An agent reads the cards before it designs a workflow."),
    system: t("react.knowledge.kind_system_detail", "how a CRM, a shop or another system works. An agent reads the cards before it designs a workflow for it."),
    catalogue: t("react.knowledge.kind_catalogue_detail", "many similar cards, such as products or suppliers. An agent uses the types and fields, and opens a card only when you name it."),
  };
  const placeLabelText = belongsTo === "workspace" ? t("react.knowledge.which_workspace", "Which workspace") : t("react.knowledge.which_project", "Which project");
  // The audiences go from the widest to the narrowest.
  const opens = base !== undefined && AUDIENCES.indexOf(audience) < AUDIENCES.indexOf(base.audience);
  const toAll = audience === "all_employees";
  const openDocuments = files.data?.files.filter((file) => !file.admins_only).map((file) => file.name);
  const title = base ? t("react.knowledge.base_settings", "Knowledge base settings") : t("react.knowledge.new_base", "New knowledge base");
  const eyebrow = t("react.knowledge.title", "Knowledge Base");
  return (
    <>
      <DsDialog
        busy={save.isPending}
        description={base
          ? t("react.knowledge.settings_description", "Choose who can read it and what workflows may do with it.")
          : t("react.knowledge.base_form_description", "Give it a clear name and choose who can read it.")}
        eyebrow={eyebrow}
        footer={
          <>
            <Button disabled={save.isPending} onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
            <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} disabled={!ready} form={FORM_ID} type="submit">
              {base ? t("react.knowledge.save", "Save") : t("react.knowledge.create", "Create")}
            </Button>
          </>
        }
        onClose={onClose}
        open={!confirmOpening && !asking}
        title={title}
      >
        <form
          className="fs-dialog-form"
          id={FORM_ID}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready) return;
            if (opens) setConfirmOpening(true);
            else save.mutate();
          }}
        >
          {base ? null : (
            <PackageSelection
              chosen={structure}
              onChoose={(next) => {
                setStructure(next);
                if (next) setKind(next.kind);
              }}
            />
          )}
          {own ? <label className="fs-field">
            <RequiredLabel>{t("react.knowledge.base_name", "Name")}</RequiredLabel>
            <input className="fs-input" maxLength={200} onChange={(event) => setName(event.target.value)} placeholder={t("react.knowledge.base_name_example", "Services")} value={name} />
          </label> : null}
          {own ? <label className="fs-field">
            <OptionalLabel>{t("react.knowledge.base_about", "What it is about")}</OptionalLabel>
            <textarea className="fs-textarea" maxLength={2000} onChange={(event) => setDescription(event.target.value)} value={description} />
          </label> : null}
          {own ? <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.what_it_holds", "What it holds")}</legend>
            <div className="fs-field-group-body fs-knowledge-rows">
              {BASE_KINDS.map((option) => (
                <DsRadio checked={kind === option} key={option} name="kind" onChange={() => setKind(option)} value={option}>
                  <span><strong>{baseKindLabel(option, t)}</strong>: {kindDetails[option]}</span>
                </DsRadio>
              ))}
            </div>
          </fieldset> : null}
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.belongs_to", "What it belongs to")}</legend>
            <div className="fs-field-group-body">
              {BELONGS_TO.map((option) => (
                <DsRadio
                  checked={belongsTo === option}
                  key={option}
                  name="belongs_to"
                  onChange={() => {
                    setBelongsTo(option);
                    setPlace(option === base?.belongs_to ? base.place_id ?? "" : "");
                  }}
                  value={option}
                >
                  {belongsToLabel(option, t)}
                </DsRadio>
              ))}
              {belongsTo === "company" ? null : (
                <DsSelect
                  ariaLabel={placeLabelText}
                  onChange={setPlace}
                  options={places[belongsTo].map((item) => ({ value: item.id, label: item.name }))}
                  placeholder={placeLabelText}
                  searchable
                  value={place}
                />
              )}
            </div>
            <span className="fs-field-helper">{t("react.knowledge.belongs_helper", "Both choices tell an agent where to look first when it designs a workflow. They do not change who can read the cards.")}</span>
          </fieldset>
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.who_reads", "Who can read")}</legend>
            <div className="fs-field-group-body">
              {AUDIENCES.map((option) => (
                <DsRadio checked={audience === option} key={option} name="audience" onChange={() => setAudience(option)} value={option}>
                  {audienceLabel(option, t)}
                </DsRadio>
              ))}
            </div>
            {readers.length ? (
              <span className="fs-field-helper">{t("react.knowledge.base_sites", "Visitors of these websites see all its published cards while all employees can read it: {names}.", { names: readers.join(", ") })}</span>
            ) : null}
            {kind === "system" && audience !== "administrators" ? (
              <span className="fs-field-helper">{t("react.knowledge.system_audience", "A system description often holds internal details. “Administrators only” suits it best.")}</span>
            ) : null}
          </fieldset>
          {base ? <WorkflowAccessFields audience={audience} base={base} form={workflows} /> : null}
          <div className="fs-form-grid">
            {own ? <div className="fs-field">
              <span className="fs-field-label">{t("react.knowledge.language", "Language of the cards")}</span>
              <DsSelect
                ariaLabel={t("react.knowledge.language", "Language of the cards")}
                onChange={setLanguage}
                options={search.languages.map((code) => ({ value: code, label: languageLabel(code, locale) }))}
                searchable
                value={language}
              />
            </div> : null}
            <div className="fs-field">
              <span className="fs-field-label">{t("react.knowledge.owner", "Responsible person")}</span>
              <DsSelect
                ariaLabel={t("react.knowledge.owner", "Responsible person")}
                onChange={setOwner}
                options={people.map((person) => ({ value: person.id, label: person.name || person.username }))}
                placeholder={t("react.knowledge.owner_me", "Me")}
                searchable
                value={owner}
              />
              <span className="fs-field-helper">{t("react.knowledge.owner_helper", "Keeps the cards up to date. This does not give access.")}</span>
            </div>
          </div>
          {base ? <SearchLimits disabled={save.isPending} limits={limits} /> : null}
          {files.data?.size_bytes?.total ? (
            <p className="fs-field-helper">
              {t("react.knowledge.settings_files", "Its documents take {size}.", { size: sizeLabel(files.data.size_bytes.total, t) })}{" "}
              <Link className="fs-link" to={filesPath(base?.id ?? "")}>{t("react.knowledge.documents", "Documents")}</Link>
            </p>
          ) : null}
          {files.data?.own_copies && files.data.files.length ? <OwnCopies /> : null}
          <DsAlert title={t("react.knowledge.privacy_title", "Where this text can go")}>
            <p>{t("react.knowledge.privacy_assistants", "ChatGPT, Claude and other connected assistants can receive what the person who asks can read here. Workflow steps can pass it to the AI models you set up.")}</p>
            {search.state === "off" ? null : (
              <p>{t("react.knowledge.privacy_openai", "Search by meaning is on: the text of published cards is sent to OpenAI in the background, even when only administrators can read the base.")}</p>
            )}
          </DsAlert>
          {onArchive ? (
            <fieldset className="fs-field-group">
              <legend>{t("react.knowledge.archive", "Archive")}</legend>
              <span className="fs-field-helper">{t("react.knowledge.archive_consequence", "Its cards disappear from search and from ChatGPT and Claude at once. You can bring the base back later.")}</span>
              <div className="fs-field-group-body">
                <Button disabled={save.isPending} onClick={onArchive} type="button" variant="secondary">{t("react.knowledge.archive_base", "Archive knowledge base")}</Button>
              </div>
            </fieldset>
          ) : null}
          {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
        </form>
      </DsDialog>
      <ConfirmActionDialog
        confirmLabel={toAll ? t("react.knowledge.open_to_all", "Open to all employees") : t("react.knowledge.open_to_operators", "Open to operators")}
        confirmTone="primary"
        consequence={toAll
          ? t("react.knowledge.open_consequence", "Every employee will be able to read all published cards, here and through ChatGPT and Claude.")
          : t("react.knowledge.open_operators_consequence", "Operators will be able to read all published cards, here and through ChatGPT and Claude.")}
        eyebrow={eyebrow}
        irreversible={false}
        onCancel={() => setConfirmOpening(false)}
        onConfirm={() => save.mutate()}
        open={confirmOpening}
        pending={save.isPending}
        pendingLabel={t("react.knowledge.saving", "Saving…")}
        title={toAll ? t("react.knowledge.open_question", "Open “{name}” to all employees?", { name }) : t("react.knowledge.open_operators_question", "Open “{name}” to operators?", { name })}
      >
        {openDocuments ? null : <p>{t("react.knowledge.open_documents_unknown", "Its documents open too, except those only administrators can open.")}</p>}
        {openDocuments?.length ? (
          <DsAlert title={t("react.knowledge.open_documents_too", "Documents that open too: {count}", { count: openDocuments.length })} tone="warning">
            <ul>
              {openDocuments.slice(0, NAMED_DOCUMENTS).map((document, index) => <li key={index}>{document}</li>)}
              {openDocuments.length > NAMED_DOCUMENTS ? <li>{t("react.shared.additional_objects_count", "and {count} more", { count: openDocuments.length - NAMED_DOCUMENTS })}</li> : null}
            </ul>
            <p>{t("react.knowledge.open_documents_detail", "If others must not open one of them, cancel, and under Documents let only administrators open it.")}</p>
          </DsAlert>
        ) : null}
        {toAll && readers.length ? <p>{t("react.knowledge.base_sites", "Visitors of these websites see all its published cards while all employees can read it: {names}.", { names: readers.join(", ") })}</p> : null}
      </ConfirmActionDialog>
    </>
  );
}
