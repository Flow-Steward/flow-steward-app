import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsSelect, OptionalLabel, RequiredLabel } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import type { I18nContextValue } from "@/lib/i18n/context";
import { fetchBase, fetchBases, fetchRelationKinds, type KnowledgeBase } from "@/pages/knowledge-base/api";
import { errorText, kindReads } from "@/pages/knowledge-base/labels";
import { usesOfResult } from "@/pages/workflows/detail/detail-closed-knowledge";
import { objectOrEmpty, textOrEmpty } from "@/pages/workflows/detail/detail-helpers";
import { hasValue, numberOrVariable } from "@/pages/workflows/detail/detail-step-value";
import { StepValueField } from "@/pages/workflows/detail/detail-step-value-field";

/* eslint-disable @typescript-eslint/no-explicit-any */
type WorkflowStepSmartSetupContext = Record<string, any>;

const KNOWLEDGE_ACTIONS = ["search", "get", "list", "compare", "save_draft", "publish", "save_links"] as const;
type KnowledgeAction = (typeof KNOWLEDGE_ACTIONS)[number];
const KIND = "knowledge_base";
const UPDATES: readonly string[] = ["compare", "save_draft", "publish", "save_links"];

const actionLabel = (action: KnowledgeAction, t: I18nContextValue["t"]) => ({
  search: t("react.workflows.knowledge_search", "Search: find cards that answer a question"),
  get: t("react.workflows.knowledge_get", "Get: read one card"),
  list: t("react.workflows.knowledge_list", "List: all cards that match"),
  compare: t("react.workflows.knowledge_compare", "Compare: find what changed in another system"),
  save_draft: t("react.workflows.knowledge_save_draft", "Save Draft: prepare cards"),
  publish: t("react.workflows.knowledge_publish", "Publish: publish a saved draft"),
  save_links: t("react.workflows.knowledge_save_links", "Save Links: links counted from data"),
})[action];

/** A base workflows may use for this action. */
const usableBase = (base: KnowledgeBase, action: string) =>
  Boolean(UPDATES.includes(action) ? base.workflow_update && !base.read_only : base.workflow_read);

/** The other card of a link may be in any base this workflow may read or update. */
const holdsOther = (base: KnowledgeBase) => usableBase(base, "search") || usableBase(base, "save_links");

/** Settings of the knowledge base step: what it does, with which base, and where the result goes. */
export function KnowledgeBaseStepSetup({ ctx, inputClass }: Readonly<{ ctx: WorkflowStepSmartSetupContext; inputClass: string }>) {
  const { t } = useI18n();
  const { renderWorkflowVariableInput, replaceStepKindConfigField, stepKindConfig } = ctx;
  const action = (textOrEmpty(stepKindConfig.action) || "search") as KnowledgeAction;
  const chosen: string[] = Array.isArray(stepKindConfig.base_ids) ? stepKindConfig.base_ids.map(textOrEmpty).filter(Boolean) : [];
  const bases = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases() });
  const offered = (bases.data?.bases ?? []).filter((base) => usableBase(base, action));
  const one = action === "search" ? "" : chosen[0] ?? "";
  const known = offered.some((base) => base.id === one);
  // A step saved with more bases than its action takes has to choose again.
  const tooMany = action !== "search" && chosen.length > (action === "save_links" ? 2 : 1);
  const detail = useQuery({ queryKey: ["knowledge", "base", one], queryFn: () => fetchBase(one), enabled: known && (action === "save_draft" || action === "list") });
  const set = (field: string, value: unknown) => replaceStepKindConfigField(KIND, field, value);
  const others = (bases.data?.bases ?? []).filter(holdsOther);
  const refused = chosen.filter((id, at) => bases.data && !(action === "save_links" && at ? others : offered).some((base) => base.id === id));
  const closed = (bases.data?.bases ?? []).filter((base) => chosen.includes(base.id) && base.audience !== "all_employees").map((base) => base.name);
  const uses = closed.length ? usesOfResult(ctx.workflowStepRows, ctx.workflowInterfaceOutputsDraft, stepKindConfig.result_target) : null;
  const kinds = useQuery({ queryKey: ["knowledge", "relation-kinds"], queryFn: fetchRelationKinds, enabled: action === "save_links" });

  // The time alone cannot tell two states apart, so a run needs both or neither.
  const withTime = Boolean(textOrEmpty(stepKindConfig.as_of).trim());
  const withState = Boolean(textOrEmpty(stepKindConfig.source_version).trim());

  // Save Draft takes one of the two; when a step has both, both are shown so that one can go.
  const withComparison = hasValue(stepKindConfig.comparison);
  const withCards = hasValue(stepKindConfig.cards);

  const variable = (field: string, label: string, placeholder: string, options: { required?: boolean; hint?: string } = {}) => (
    <StepValueField
      hint={options.hint}
      inputClass={inputClass}
      key={field}
      label={label}
      onChange={(value) => set(field, value)}
      onValidationChange={ctx.onStepInputValidationChange}
      panelId={`knowledge-base-${field}`}
      placeholder={placeholder}
      renderVariable={renderWorkflowVariableInput}
      required={options.required}
      value={stepKindConfig[field]}
    />
  );

  const filters = objectOrEmpty(stepKindConfig.filters);
  const setFilter = (name: string, value: string) => {
    const next: Record<string, unknown> = { ...filters, [name]: value };
    if (!value) delete next[name];
    set("filters", next);
  };
  const types = detail.data?.types ?? [];
  const typeName = action === "save_draft" ? textOrEmpty(stepKindConfig.entity_type) : textOrEmpty(filters.entity_type);
  const typeLabel = t("react.knowledge.entity_type", "Type");
  // A type may be named by its key in a standard; it is then shown as it is written.
  const typeOptions = (value: string) => [...types.map((type) => type.name), ...(value && !types.some((type) => type.name === value) ? [value] : [])].map((name) => ({ value: name, label: name }));
  const typeSelect = (value: string, change: (name: string) => void) => (
    <div className="block text-xs text-[var(--fs-text-secondary)]">
      <OptionalLabel>{typeLabel}</OptionalLabel>
      <DsSelect ariaLabel={typeLabel} className="mt-1" onChange={change} options={[{ value: "", label: t("react.workflows.knowledge_any_type", "Not chosen") }, ...typeOptions(value)]} value={value} />
    </div>
  );

  const card = objectOrEmpty(stepKindConfig.card);
  const fields = objectOrEmpty(card.fields);
  const column = (label: string, value: unknown, change: (name: string) => void, example = t("react.workflows.knowledge_column", "Column of the table")) => (
    <label className="block text-xs text-[var(--fs-text-secondary)]" key={label}>
      <span>{label}</span>
      <input className={inputClass} onChange={(event) => change(event.target.value)} placeholder={example} value={textOrEmpty(value)} />
    </label>
  );
  const setPart = (part: string) => (name: string) => {
    const next: Record<string, unknown> = { ...card, [part]: name };
    if (!name) delete next[part];
    set("card", next);
  };
  const setField = (key: string) => (name: string) => {
    const next: Record<string, unknown> = { ...fields, [key]: name };
    if (!name) delete next[key];
    set("card", { ...card, fields: next });
  };
  const original = objectOrEmpty(stepKindConfig.original);
  const setOriginal = (part: string) => (value: string | number) => {
    const next: Record<string, unknown> = { ...original, [part]: value };
    if (!value) delete next[part];
    set("original", next.file ? next : {});
  };
  const link = objectOrEmpty(stepKindConfig.link);
  const setLink = (part: string) => (name: string) => {
    const next: Record<string, unknown> = { ...link, [part]: name };
    if (!name) delete next[part];
    set("link", next);
  };
  const chooseFirst = (value: string) => {
    if (!value) return [];
    return action === "save_links" && chosen[1] && chosen[1] !== value ? [value, chosen[1]] : [value];
  };
  const changeAction = (next: string) => {
    if (next === action) return;
    set("action", next);
    if (next === "search" || chosen.length < 2) return;
    // Every other action works with one base, so the first it may use stays.
    const usable = chosen.find((id) => bases.data?.bases.some((base) => base.id === id && usableBase(base, next)));
    set("base_ids", [usable ?? chosen[0]]);
  };
  const refusedName = (id: string) => bases.data?.bases.find((base) => base.id === id)?.name ?? t("react.workflows.knowledge_base_gone", "Archived or deleted knowledge base");
  const kindLabel = t("react.workflows.knowledge_link_kind", "Kind of link");
  const otherLabel = t("react.workflows.knowledge_other_base", "Knowledge base of the other card");
  const baseLabel = action === "search" ? t("react.workflows.knowledge_bases", "Knowledge bases") : t("react.workflows.knowledge_base", "Knowledge base");
  const missingLabel = t("react.workflows.knowledge_missing", "What a missing record means");
  const actionName = t("react.workflows.knowledge_action", "What to do");

  return (
    <div className="space-y-3 rounded-xl border border-[var(--fs-border-default)] bg-[var(--fs-bg-surface-muted)] p-3">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-[var(--fs-text-tertiary)]">{t("react.workflows.knowledge_base", "Knowledge base")}</p>
      <div className="block text-xs text-[var(--fs-text-secondary)]">
        <RequiredLabel>{actionName}</RequiredLabel>
        <DsSelect ariaLabel={actionName} className="mt-1" onChange={changeAction} options={KNOWLEDGE_ACTIONS.map((item) => ({ value: item, label: actionLabel(item, t) }))} value={action} />
      </div>
      <div className="block text-xs text-[var(--fs-text-secondary)]">
        <RequiredLabel>{baseLabel}</RequiredLabel>
        {action === "search" ? (
          <div className="mt-1 space-y-1">
            {offered.map((base) => (
              <label className="flex items-center gap-2 text-[var(--fs-text-primary)]" key={base.id}>
                <input checked={chosen.includes(base.id)} className="h-4 w-4 accent-[var(--fs-action-primary)]" onChange={(event) => set("base_ids", event.target.checked ? [...chosen, base.id] : chosen.filter((id) => id !== base.id))} type="checkbox" />
                <span>{base.name}</span>
              </label>
            ))}
            {refused.map((id) => (
              <label className="flex items-center gap-2 text-[var(--fs-text-primary)]" key={id}>
                <input checked className="h-4 w-4 accent-[var(--fs-action-primary)]" onChange={() => set("base_ids", chosen.filter((item) => item !== id))} type="checkbox" />
                <span>{t("react.workflows.knowledge_base_refused", "{name} (may not be used)", { name: refusedName(id) })}</span>
              </label>
            ))}
          </div>
        ) : (
          <DsSelect ariaLabel={baseLabel} className="mt-1" onChange={(value) => set("base_ids", chooseFirst(value))} options={offered.map((base) => ({ value: base.id, label: base.name }))} placeholder={t("react.workflows.knowledge_choose_base", "Choose a knowledge base")} required searchable value={known && !tooMany ? one : ""} />
        )}
      </div>
      {bases.data && !offered.length ? (
        <DsAlert title={UPDATES.includes(action) ? t("react.workflows.knowledge_none_update", "No knowledge base can be updated by workflows") : t("react.workflows.knowledge_none_read", "No knowledge base can be read by workflows")} tone="warning">
          <p>{t("react.workflows.knowledge_none_detail", "Open a base under Knowledge Base and allow it in its settings, under “Use in workflows”.")} <Link to="/knowledge">{t("react.knowledge.title", "Knowledge Base")}</Link></p>
        </DsAlert>
      ) : null}
      {refused.length ? (
        <DsAlert title={t("react.workflows.knowledge_refused", "This step names a base it may not use")} tone="warning">
          <p>{t("react.workflows.knowledge_refused_detail", "The base was closed to workflows, archived or deleted. Allow it again in its settings, or choose another one.")}</p>
        </DsAlert>
      ) : null}
      {bases.isError ? <DsAlert title={errorText(bases.error, t)} tone="danger" /> : null}
      {uses ? (
        <DsAlert title={t("react.workflows.knowledge_restricted", "Only administrators see these runs in full")} tone="neutral">
          <p>{t("react.workflows.knowledge_restricted_detail", "Not all employees can read {names}. Others see the status of a run, the outputs this workflow declares and the fields of a review.", { names: closed.join(", ") })}</p>
          {uses.receivers.length ? <p>{t("react.workflows.knowledge_receivers", "These steps receive what this step reads: {steps}.", { steps: uses.receivers.join(", ") })}</p> : null}
        </DsAlert>
      ) : null}
      {uses?.outputs.length ? (
        <DsAlert title={t("react.workflows.knowledge_open_output", "An output shows the card as it is")} tone="warning">
          <p>{t("react.workflows.knowledge_open_output_detail", "Everybody who sees the run can read {outputs}. Declare only what others may know, for example a price that a later step calculates.", { outputs: uses.outputs.join(", ") })}</p>
        </DsAlert>
      ) : null}

      {action === "search" ? variable("query", t("react.workflows.knowledge_query", "What to look for"), "state.inputs.question", { required: true }) : null}
      {action === "get" ? (
        <div className="grid gap-2 sm:grid-cols-2">
          {variable("card_id", t("react.workflows.knowledge_card_id", "ID of the card"), "state.found.results[0].card_id")}
          {variable("card_key", t("react.workflows.knowledge_card_key", "or its key"), "state.inputs.sku")}
        </div>
      ) : null}
      {action === "list" ? (
        <div className="grid gap-2 sm:grid-cols-2">
          {typeSelect(typeName, (value) => setFilter("entity_type", value))}
          {column(t("react.knowledge.category", "Category"), filters.category, (value) => setFilter("category", value))}
        </div>
      ) : null}
      {action === "compare" ? (
        <>
          {variable("records", t("react.workflows.knowledge_records", "All records of the source"), "state.rows", { required: true, hint: t("react.workflows.knowledge_records_hint", "The result of a Dataset query or a Tabular feed step. Only new and changed records go on to the next steps.") })}
          <div className="grid gap-2 sm:grid-cols-2">
            {column(t("react.workflows.knowledge_sync_set", "Name of these records"), stepKindConfig.sync_set, (value) => set("sync_set", value), "hotels")}
            {column(t("react.workflows.knowledge_record_key", "Column that names a record"), stepKindConfig.record_key, (value) => set("record_key", value), "id")}
          </div>
          <div className="block text-xs text-[var(--fs-text-secondary)]">
            <RequiredLabel>{missingLabel}</RequiredLabel>
            <DsSelect
              ariaLabel={missingLabel}
              className="mt-1"
              onChange={(value) => {
                set("full_list", value === "full");
                set("replace_waiting", value === "changes");
              }}
              options={[
                { value: "full", label: t("react.workflows.knowledge_full_list", "This is the full list: unpublish the cards of missing records") },
                { value: "part", label: t("react.workflows.knowledge_addition", "This is an addition: leave other cards as they are") },
                { value: "changes", label: t("react.workflows.knowledge_all_changes", "These are all changes since the publication: others that wait in the draft were taken back") },
              ]}
              placeholder={t("react.workflows.knowledge_choose_missing", "Choose")}
              required
              value={typeof stepKindConfig.full_list === "boolean" ? (stepKindConfig.full_list ? "full" : stepKindConfig.replace_waiting === true ? "changes" : "part") : ""}
            />
          </div>
          {variable("earlier", t("react.workflows.knowledge_earlier", "The same list, read a moment before"), "state.first_look.files", { hint: t("react.workflows.knowledge_earlier_hint", "For a folder: a file that changed in between is still being written and waits for the next run.") })}
          <div className="grid gap-2 sm:grid-cols-2">
            {variable("as_of", t("react.workflows.knowledge_as_of", "When the source was like that"), "state.inputs.released_at", { hint: t("react.workflows.knowledge_as_of_hint", "A date and time. A run that comes late then does not undo a newer state.") })}
            {variable("source_version", t("react.workflows.knowledge_source_version", "Which state of the source it was"), "state.commit", { hint: t("react.workflows.knowledge_source_version_hint", "For a repository the full hash of the commit, not a tag: a tag can be moved. Of two states with the same time the first one stays.") })}
          </div>
          {withTime !== withState ? (
            <DsAlert title={withTime ? t("react.workflows.knowledge_state_missing", "The state of the source is missing") : t("react.workflows.knowledge_time_missing", "The time of the source is missing")} tone="warning">
              <p>{t("react.workflows.knowledge_time_and_state", "Fill in “When the source was like that” and “Which state of the source it was” together, or leave both empty. With only one of them the workflow cannot run.")}</p>
            </DsAlert>
          ) : null}
          {variable("seen", t("react.workflows.knowledge_seen", "Records seen in earlier parts"), "state.changes.seen", { hint: t("react.workflows.knowledge_seen_hint", "Only when a long source is read in parts.") })}
        </>
      ) : null}
      {action === "save_draft" ? (
        <>
          {withComparison && !withCards ? null : variable("cards", t("react.workflows.knowledge_cards", "Rows or cards to save"), "state.rows.rows", { required: true, hint: t("react.workflows.knowledge_cards_hint", "For example the rows of a Tabular feed step.") })}
          {withCards && !withComparison ? null : variable("comparison", t("react.workflows.knowledge_comparison", "or the result of a Compare step"), "state.changes")}
          {withComparison || hasValue(stepKindConfig.texts) ? variable("texts", t("react.workflows.knowledge_texts", "Texts a model wrote, by the key of the record"), "state.texts") : null}
          {typeSelect(typeName, (value) => set("entity_type", value))}
          <p className="text-[11px] text-[var(--fs-text-tertiary)]">{t("react.workflows.knowledge_columns_hint", "Say which column of the table goes where. The values are copied as they are, without a model.")}</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {column(t("react.workflows.knowledge_key_column", "Key that never changes"), card.card_key, setPart("card_key"))}
            {column(t("react.knowledge.card_title", "Title"), card.title, setPart("title"))}
            {column(t("react.knowledge.card_text", "Text"), card.description, setPart("description"))}
            {column(t("react.knowledge.categories", "Categories"), card.categories, setPart("categories"))}
            {(types.find((type) => type.name === typeName)?.fields ?? []).filter((field) => !field.fields.length).map((field) => column(field.label, fields[field.key], setField(field.key)))}
          </div>
        </>
      ) : null}
      {action === "save_draft" ? (
        <fieldset className="space-y-2">
          <legend className="text-xs text-[var(--fs-text-secondary)]">{t("react.workflows.knowledge_original", "Keep the file the rows came from")}</legend>
          <p className="text-[11px] text-[var(--fs-text-tertiary)]">{t("react.workflows.knowledge_original_hint", "The cards then link to it. Everybody who reads the base can open the file. A file of the same name is stored as a newer version.")}</p>
          <label className="block text-xs text-[var(--fs-text-secondary)]">
            <OptionalLabel>{t("react.workflows.knowledge_original_file", "File of the run")}</OptionalLabel>
            {renderWorkflowVariableInput({
              ariaLabel: t("react.workflows.knowledge_original_file", "File of the run"),
              className: inputClass,
              onChange: setOriginal("file"),
              panelId: "knowledge-base-original-file",
              placeholder: "state.inputs.price_list",
              value: textOrEmpty(original.file),
            })}
          </label>
          {textOrEmpty(original.file) ? (
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block text-xs text-[var(--fs-text-secondary)]">
                <OptionalLabel>{t("react.workflows.knowledge_original_row", "Row of the first card")}</OptionalLabel>
                <input className={inputClass} inputMode="numeric" onChange={(event) => setOriginal("first_row")(numberOrVariable(event.target.value))} placeholder="2" value={textOrEmpty(original.first_row)} />
                <span className="mt-1 block text-[11px] text-[var(--fs-text-tertiary)]">{t("react.workflows.knowledge_original_row_hint", "Only when the step gets every row of the file in its order.")}</span>
              </label>
              <label className="block text-xs text-[var(--fs-text-secondary)]">
                <OptionalLabel>{t("react.workflows.knowledge_original_name", "Name of the file")}</OptionalLabel>
                <input className={inputClass} onChange={(event) => setOriginal("name")(event.target.value)} placeholder="{{ state.file.record.name }}" value={textOrEmpty(original.name)} />
              </label>
              <label className="block text-xs text-[var(--fs-text-secondary)]">
                <OptionalLabel>{t("react.workflows.knowledge_original_sheet", "Sheet")}</OptionalLabel>
                <input className={inputClass} onChange={(event) => setOriginal("sheet")(event.target.value)} value={textOrEmpty(original.sheet)} />
              </label>
            </div>
          ) : null}
        </fieldset>
      ) : null}
      {action === "save_links" ? (
        <>
          <div className="block text-xs text-[var(--fs-text-secondary)]">
            <OptionalLabel>{otherLabel}</OptionalLabel>
            <DsSelect ariaLabel={otherLabel} className="mt-1" onChange={(value) => set("base_ids", [one, value].filter(Boolean))} options={[{ value: "", label: t("react.workflows.knowledge_same_base", "The same one") }, ...others.filter((base) => base.id !== one).map((base) => ({ value: base.id, label: base.name }))]} searchable value={chosen[1] ?? ""} />
          </div>
          <div className="block text-xs text-[var(--fs-text-secondary)]">
            <RequiredLabel>{kindLabel}</RequiredLabel>
            <DsSelect ariaLabel={kindLabel} className="mt-1" onChange={(value) => set("link_kind", value)} options={(kinds.data?.kinds ?? []).filter((kind) => !kind.hidden).map((kind) => ({ value: kind.name, label: kindReads(kind, false, t) }))} placeholder={t("react.workflows.knowledge_choose_kind", "Choose a kind of link")} required searchable value={textOrEmpty(stepKindConfig.link_kind)} />
          </div>
          {variable("links", t("react.workflows.knowledge_links", "Pairs of cards that were counted"), "state.pairs", { required: true, hint: t("react.workflows.knowledge_links_hint", "The result of a Dataset query: every row is one pair. The new links replace all links this workflow counted before.") })}
          <div className="grid gap-2 sm:grid-cols-2">
            {column(t("react.workflows.knowledge_link_from", "Column with the key of the first card"), link.from, setLink("from"), "board")}
            {column(t("react.workflows.knowledge_link_to", "Column with the key of the other card"), link.to, setLink("to"), "screw")}
            {column(t("react.workflows.knowledge_link_strength", "Column with the strength"), link.strength, setLink("strength"), "strength")}
            {column(t("react.workflows.knowledge_link_cases", "Column with the number of cases"), link.cases, setLink("cases"), "cases")}
          </div>
          <label className="block text-xs text-[var(--fs-text-secondary)]">
            <OptionalLabel>{t("react.workflows.knowledge_min_strength", "Leave out links weaker than")}</OptionalLabel>
            <input className={inputClass} inputMode="decimal" onChange={(event) => set("min_strength", event.target.value)} value={textOrEmpty(stepKindConfig.min_strength)} />
          </label>
        </>
      ) : null}
      {action === "publish" ? variable("draft", t("react.workflows.knowledge_draft", "Result of the Save Draft step"), "state.saved_draft", { required: true }) : null}
      {action === "search" || action === "list" ? (
        <label className="block text-xs text-[var(--fs-text-secondary)]">
          <OptionalLabel>{t("react.workflows.knowledge_limit", "At most this many cards")}</OptionalLabel>
          <input className={inputClass} inputMode="numeric" onChange={(event) => set("limit", numberOrVariable(event.target.value))} placeholder={action === "search" ? "8" : "200"} value={textOrEmpty(stepKindConfig.limit)} />
        </label>
      ) : null}
      {variable("result_target", t("react.workflows.result_target_variant_6c946b46", "Result target"), "state.knowledge_result", { required: true })}
    </div>
  );
}
