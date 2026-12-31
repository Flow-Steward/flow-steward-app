import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { formatUserDateTime } from "@/lib/time/user-timezone";
import { isHttpError } from "@/lib/http/errors";
import type { Audience, BaseKind, BelongsTo, CardState, DraftSummary, FieldKind, FieldProblem, KnowledgeBase, LinkedWorkflow, RelationKind, Source, TypeField } from "@/pages/knowledge-base/api";
import { payloadValue } from "@/pages/operator/run-errors";

type Translate = I18nContextValue["t"];

export const AUDIENCES: readonly Audience[] = ["all_employees", "operators", "administrators"];

export function audienceLabel(audience: Audience, t: Translate = fallbackContext.t): string {
  switch (audience) {
    case "all_employees":
      return t("react.knowledge.audience_all", "All employees");
    case "operators":
      return t("react.knowledge.audience_operators", "Operators and administrators");
    default:
      return t("react.knowledge.audience_admins", "Administrators only");
  }
}

export const BASE_KINDS: readonly BaseKind[] = ["general", "system", "catalogue"];
export const BELONGS_TO: readonly BelongsTo[] = ["company", "workspace", "project"];

export function baseKindLabel(kind: BaseKind, t: Translate = fallbackContext.t): string {
  switch (kind) {
    case "system":
      return t("react.knowledge.kind_system", "System description");
    case "catalogue":
      return t("react.knowledge.kind_catalogue", "Catalogue");
    default:
      return t("react.knowledge.kind_general", "General knowledge");
  }
}

export function belongsToLabel(belongsTo: BelongsTo, t: Translate = fallbackContext.t): string {
  switch (belongsTo) {
    case "workspace":
      return t("react.knowledge.belongs_workspace", "A workspace");
    case "project":
      return t("react.knowledge.belongs_project", "A project");
    default:
      return t("react.knowledge.belongs_company", "The whole company");
  }
}

/** "Project: Shop"; a base whose place was deleted says so. */
export function placeLabel(base: Pick<KnowledgeBase, "belongs_to" | "place_id" | "place_name">, t: Translate = fallbackContext.t): string {
  if (base.belongs_to === "company") return belongsToLabel("company", t);
  if (!base.place_id) return t("react.knowledge.place_deleted", "Deleted place");
  return base.belongs_to === "workspace"
    ? t("react.knowledge.in_workspace", "Workspace: {name}", { name: base.place_name })
    : t("react.knowledge.in_project", "Project: {name}", { name: base.place_name });
}

export function fieldKindLabel(kind: FieldKind, t: Translate = fallbackContext.t): string {
  switch (kind) {
    case "long_text":
      return t("react.knowledge.field_long_text", "Long text");
    case "number":
      return t("react.knowledge.field_number", "Number");
    case "date":
      return t("react.knowledge.field_date", "Date");
    case "choice":
      return t("react.knowledge.field_choice", "One of a list");
    case "choices":
      return t("react.knowledge.field_choices", "Several of a list");
    case "yes_no":
      return t("react.knowledge.field_yes_no", "Yes or no");
    case "link":
      return t("react.knowledge.field_link", "Link");
    case "email":
      return t("react.knowledge.field_email", "Email");
    case "group":
      return t("react.knowledge.field_group", "Group of fields");
    case "rows":
      return t("react.knowledge.field_rows", "Rows of a table");
    default:
      return t("react.knowledge.field_text", "Text");
  }
}

/** What is wrong with the value of one field, in the reader's language. */
export function valueProblemText(field: TypeField | undefined, problem: FieldProblem, t: Translate): string {
  if (problem.code !== "invalid" || !field) return problemText(problem, t);
  switch (field.kind) {
    case "number":
      return t("react.knowledge.problem_number", "Enter a number.");
    case "date":
      return t("react.knowledge.problem_date", "Enter a date.");
    case "choice":
    case "choices":
      return t("react.knowledge.problem_choice", "Choose from the list.");
    case "link":
      return t("react.knowledge.problem_url", "Enter a link that starts with http:// or https://.");
    case "email":
      return t("react.knowledge.problem_email", "Enter an email address.");
    default:
      return problem.message;
  }
}

export function workflowName(workflow: LinkedWorkflow, t: Translate = fallbackContext.t): string {
  return workflow.missing ? t("react.knowledge.workflow_deleted", "Deleted workflow ({id})", { id: workflow.workflow_id }) : workflow.name || workflow.workflow_id;
}

/** How a link reads from this card, in either direction. A kind of the company has its own
 * words, the same in every language. */
export function relationLabel(relation: string, t: Translate = fallbackContext.t): string {
  switch (relation) {
    case "applies_to":
      return t("react.knowledge.relation_applies_to", "Condition for");
    case "has_condition":
      return t("react.knowledge.relation_has_condition", "Condition");
    case "part_of":
      return t("react.knowledge.relation_part_of", "Part of");
    case "has_part":
      return t("react.knowledge.relation_has_part", "Contains");
    case "contradicts":
      return t("react.knowledge.relation_contradicts", "Contradicts");
    case "related":
      return t("react.knowledge.relation_related", "Related to");
    default:
      return relation;
  }
}

const REVERSE_CODES: Record<string, string> = { applies_to: "has_condition", part_of: "has_part" };

/** The kind as the card that has the link shows it, or the card it leads to. */
export function kindReads(kind: RelationKind, reverse: boolean, t: Translate = fallbackContext.t): string {
  if (kind.built_in) return relationLabel(reverse ? REVERSE_CODES[kind.kind] ?? kind.kind : kind.kind, t);
  return (reverse && kind.reverse_name) || kind.name;
}

export function kindMeaning(kind: RelationKind, t: Translate = fallbackContext.t): string {
  switch (kind.kind) {
    case "applies_to":
      return t("react.knowledge.meaning_applies_to", "The rule or price on this card holds for the other card.");
    case "part_of":
      return t("react.knowledge.meaning_part_of", "What this card describes belongs to the other card.");
    case "contradicts":
      return t("react.knowledge.meaning_contradicts", "The two cards disagree. Assistants show both and ask which one is right.");
    case "related":
      return t("react.knowledge.meaning_related", "The other card is worth reading too.");
    default:
      return kind.meaning;
  }
}

export function noticeLabel(notice: string, t: Translate = fallbackContext.t): string {
  switch (notice) {
    case "review_overdue":
      return t("react.knowledge.notice_review", "Due for review");
    case "not_yet_valid":
      return t("react.knowledge.notice_not_yet", "Not valid yet");
    case "no_longer_valid":
      return t("react.knowledge.notice_expired", "No longer valid");
    case "newer_source":
      return t("react.knowledge.notice_newer_source", "A newer version of its document exists");
    case "absent_from_system":
      return t("react.knowledge.notice_absent", "No longer in the system");
    default:
      return notice;
  }
}

/** What was decided about a card whose subject the described system no longer has. */
export function absentLabel(absent: string | undefined, t: Translate = fallbackContext.t): string {
  if (absent === "marked") return noticeLabel("absent_from_system", t);
  return absent === "kept" ? t("react.knowledge.kept_absent", "Kept, although the description no longer has it") : "";
}

export function languageLabel(code: string, locale: string): string {
  try {
    const name = new Intl.DisplayNames([locale], { type: "language" }).of(code) ?? code;
    return name.charAt(0).toLocaleUpperCase(locale) + name.slice(1);
  } catch {
    return code;
  }
}

export function errorCode(error: unknown): string {
  const code = isHttpError(error) ? payloadValue(error.payload, "code") : "";
  return typeof code === "string" ? code : "";
}

function serverProblems(error: unknown): FieldProblem[] {
  const raw = isHttpError(error) ? payloadValue(error.payload, "errors") : null;
  return Array.isArray(raw) ? (raw as FieldProblem[]) : [];
}

/** What the server found wrong, field by field. The path loses its `cards[…].` prefix. */
export function fieldProblems(error: unknown): FieldProblem[] {
  return serverProblems(error).map((problem) => ({ ...problem, path: problem.path.replace(/^cards\[[^\]]*\]\./, "") }));
}

export function problemText(problem: FieldProblem, t: Translate): string {
  if (/^relations\[\d+\]\.kind$/.test(problem.path)) {
    if (problem.code === "not_confirmed") return t("react.knowledge.problem_link_proposed", "This kind of link is new. An administrator has to add it first, or you can choose another one.");
    return problem.code === "wrong_type"
      ? t("react.knowledge.problem_link_type", "This kind of link connects cards of other types. Choose another card or another kind.")
      : t("react.knowledge.problem_link_kind", "This kind of link is not used any more. Choose another one.");
  }
  switch (problem.code) {
    case "unknown_category":
    case "unknown_tag":
      return t("react.knowledge.bad_choice", "Remove unavailable values and choose from the list.");
    case "required":
      return t("react.knowledge.problem_required", "Fill this in to publish.");
    case "too_long":
      return t("react.knowledge.problem_too_long", "This text is too long.");
    case "not_found":
      return t("react.knowledge.problem_not_found", "This card is no longer available.");
    default:
      if (problem.path.endsWith(".url")) return t("react.knowledge.problem_url", "Enter a link that starts with http:// or https://.");
      if (problem.path === "valid_to") return t("react.knowledge.problem_valid_to", "The end date is before the start date.");
      return problem.message;
  }
}

/** The version of the document and the place in it, such as "version 2, page 3". */
export function sourcePlace(source: Source, t: Translate): string {
  return [
    source.version ? t("react.knowledge.source_version", "version {number}", { number: source.version }) : "",
    source.page ? t("react.knowledge.source_page", "page {number}", { number: source.page }) : "",
    source.sheet ? t("react.knowledge.source_sheet", "sheet {name}", { name: source.sheet }) : "",
    source.row ? t("react.knowledge.source_row", "row {number}", { number: source.row }) : "",
  ].filter(Boolean).join(", ");
}

/** Who a draft is from, and whether an assistant prepared it for them. */
export function draftAuthor(draft: Readonly<{ author: string; arrived_via: string }>, t: Translate): string {
  return draft.arrived_via === "mcp" ? t("react.knowledge.author_assistant", "{name} through an assistant", { name: draft.author }) : authorName(draft.author, t);
}

/** One card is called by its title. Several have no name of their own: they are what somebody
 * sent at some moment. */
export function draftTitle(draft: DraftSummary, t: Translate, timezone: string): string {
  if (draft.card_count === 1 && !draft.whole && draft.first_title) return draft.first_title;
  if (draft.card_count) return t("react.knowledge.upload_cards", "{upload}, cards: {count}", { upload: uploadName(draft, t, timezone), count: draft.card_count });
  return draft.gone_count && !draft.card_count
    ? t("react.knowledge.gone_in_source", "Gone from the source ({count})", { count: draft.gone_count })
    : t("react.knowledge.untitled", "Untitled");
}

export function stateLabel(state: CardState, t: Translate): string {
  if (state === "draft") return t("react.knowledge.state_draft", "Draft");
  if (state === "changed") return t("react.knowledge.change_changed", "Changed");
  return t("react.knowledge.state_published", "Published");
}

/** Who sent the cards, and when. */
export function uploadName(draft: DraftSummary, t: Translate, timezone: string): string {
  const from = draft.arrived_via === "import" ? t("react.knowledge.upload_import", "Import") : draftAuthor(draft, t);
  return `${from}, ${formatUserDateTime(draft.created_at ?? draft.updated_at, timezone)}`;
}

/** Who wrote it. A workflow signs as itself, not as the person who started it. */
export function authorName(author: string, t: Translate): string {
  const [, workflow] = /^workflow:(.+)$/.exec(author) ?? [];
  return workflow ? t("react.knowledge.author_workflow", "workflow {name}", { name: workflow }) : author;
}

export function arrivedLabel(via: string, t: Translate): string {
  if (via === "mcp") return t("react.knowledge.via_assistant", "through an assistant");
  if (via === "workflow") return t("react.knowledge.via_workflow", "by a workflow");
  return t("react.knowledge.via_hand", "by hand");
}

/** Why a whole file of prepared cards was refused, before any line was read. */
function cardsFileError(error: unknown, t: Translate): string {
  const [problem] = fieldProblems(error);
  switch (problem?.code) {
    case "not_text":
    case "no_cards":
      return t("react.knowledge.error_cards_file", "This is not a file of prepared cards. Ask your assistant to prepare one: text with one card in each line.");
    case "too_large":
    case "too_many":
      return t("react.knowledge.error_cards_file_large", "This file is too large. Ask your assistant to split it: at most 10,000 cards in one file.");
    default:
      return problem ? `${problem.path}: ${problem.message}` : t("react.knowledge.error_unknown", "Something went wrong. Try again.");
  }
}

const serverText = (error: unknown, t: Translate): string =>
  error instanceof Error && error.message ? error.message : t("react.knowledge.error_unknown", "Something went wrong. Try again.");

/** What keeps cards from being published. One left behind can be needed by one that is complete. */
function incompleteText(problems: FieldProblem[], t: Translate): string {
  if (problems.some((problem) => problem.path.endsWith("].standard.manifest"))) {
    return t("react.knowledge.error_system_card", "Nothing was published: these cards describe a system, and its main card, which says what was studied, has to be published before them or together with them.");
  }
  const linking = problems.filter((problem) => problem.code === "not_published" || (problem.code === "not_found" && problem.path.includes("].standard.")));
  const names = [...new Set(linking.map((problem) => /^cards\[(.*?)\]/.exec(problem.path)?.[1] ?? "").filter(Boolean))];
  if (names.length) {
    return t("react.knowledge.error_linked_unpublished", "Nothing was published: these cards link to cards that are not published: {names}. Publish the linked cards too, or remove the links.", { names: names.slice(0, 5).join(", ") + (names.length > 5 ? "…" : "") });
  }
  return t("react.knowledge.error_incomplete", "Some of these cards are not complete, so none of them was published.");
}

/** Why an answer about the draft was refused. The page has loaded the newer version by then. */
export function draftErrorText(error: unknown, t: Translate): string {
  return errorCode(error) === "knowledge_draft_changed"
    ? t("react.knowledge.error_draft_newer", "Someone changed this draft after you looked at it, so nothing was done. The page now shows the new version. Look at it and decide again.")
    : errorText(error, t);
}

/** The server's refusal in the reader's language; an unknown one keeps the server's words. */
export function errorText(error: unknown, t: Translate): string {
  switch (errorCode(error)) {
    case "knowledge_taxonomy_changed":
      return t("react.knowledge.taxonomy_changed", "Someone changed the taxonomies of this base meanwhile. What they are now is loaded: check your change and save it again.");
    case "knowledge_taxonomy_in_use":
      return t("react.knowledge.taxonomy_in_use", "Remove these categories or tags from published cards and active drafts before deleting them.");
    case "knowledge_taxonomy_invalid":
      return t("react.knowledge.taxonomy_invalid", "Check for duplicate names, invalid parents or unavailable entity types.");
    case "knowledge_base_not_found":
      return t("react.knowledge.error_base", "This knowledge base does not exist, or you do not have access to it.");
    case "knowledge_card_not_found":
      return t("react.knowledge.error_card", "This card does not exist.");
    case "knowledge_card_withdrawn":
      return t("react.knowledge.error_withdrawn", "This card was withdrawn and is no longer published.");
    case "knowledge_draft_not_found":
      return t("react.knowledge.error_draft", "This draft does not exist, or it belongs to someone else.");
    case "knowledge_draft_closed":
      return t("react.knowledge.error_draft_closed", "This draft was already published or discarded.");
    case "knowledge_draft_changed":
      return t("react.knowledge.error_draft_changed", "The draft has changed since you opened it. Reload the page and check it again.");
    case "knowledge_card_changed":
      return t("react.knowledge.error_card_changed", "Someone published this card again after you opened it, so it was not deleted. Reload the page and look at it first.");
    case "knowledge_file_changed":
      return t("react.knowledge.error_file_changed", "Someone added a newer version of this document, so it was not deleted. Close this and look at it first.");
    case "knowledge_card_conflict":
      return t("react.knowledge.error_conflict", "Someone published another version while you were editing. Check the differences and publish again.");
    case "knowledge_card_incomplete":
      return incompleteText(serverProblems(error), t);
    case "knowledge_type_not_found":
      return t("react.knowledge.error_type", "This type does not exist.");
    case "knowledge_type_changed":
      return t("react.knowledge.error_type_changed", "Someone changed this type while you were editing. Reload the page and make your change again.");
    case "knowledge_type_in_use":
      return t("react.knowledge.error_type_in_use", "Cards still have this type. Give them another type first. They may be unpublished, wait in a draft or be in Trash.");
    case "knowledge_relation_kind_not_found":
      return t("react.knowledge.error_kind", "This kind of link does not exist.");
    case "knowledge_relation_kind_changed":
      return t("react.knowledge.error_kind_changed", "Someone changed this kind of link while you were editing. Reload the page and make your change again.");
    case "knowledge_relation_kind_in_use":
      return t("react.knowledge.error_kind_in_use", "Cards, or their older versions, have links of this kind, so it stays. You can stop offering it for new links.");
    case "knowledge_relation_kind_invalid":
    case "knowledge_type_invalid":
    case "knowledge_card_invalid":
    case "knowledge_base_invalid":
      return t("react.knowledge.error_invalid", "Check the marked fields.");
    case "knowledge_file_not_found":
      return t("react.knowledge.error_file", "This document does not exist any more.");
    case "knowledge_file_admins_only":
      return t("react.knowledge.error_file_admins", "Only administrators can open this document.");
    case "knowledge_file_close_forbidden":
      return t("react.knowledge.error_file_close", "This base already has this document as “{name}”, and everybody who reads the base can open it. Ask an administrator to close it.", { name: String(isHttpError(error) ? payloadValue(error.payload, "name") ?? "" : "") });
    case "knowledge_file_version_forbidden":
      return t("react.knowledge.error_file_version", "Only an administrator adds a newer version of a document.");
    case "knowledge_file_empty":
      return t("react.knowledge.error_file_empty", "This file is empty.");
    case "knowledge_file_too_large":
      return t("react.knowledge.error_file_large", "This file is too large.");
    case "knowledge_file_type_not_allowed":
      return t("react.knowledge.error_file_type", "Files of this type cannot be stored here.");
    case "knowledge_file_name_invalid":
      return t("react.knowledge.error_file_name", "Rename the file: its name has characters that are not allowed.");
    case "knowledge_file_unsafe":
      return t("react.knowledge.error_file_unsafe", "This archive is not safe to store.");
    case "knowledge_file_storage_unavailable":
      return t("react.knowledge.error_file_storage", "The file could not be stored. Try again.");
    case "knowledge_import_changed":
      return t("react.knowledge.error_import_changed", "Something changed after you checked the folder, so nothing was saved.");
    case "knowledge_draft_revision_required":
      return t("react.knowledge.error_draft_unseen", "This page does not know which version of the draft you looked at, so nothing was added.");
    case "knowledge_import_invalid":
      return t("react.knowledge.error_import", "This description cannot be read. Choose its folder, or a ZIP file of it.");
    case "knowledge_cards_file_invalid":
      return cardsFileError(error, t);
    case "knowledge_type_does_not_fit":
      return t("react.knowledge.error_type_does_not_fit", "Some values do not fit the fields of this type. Add the new type instead, or correct the cards.");
    case "knowledge_batch_has_errors":
      return t("react.knowledge.error_file_lines", "Some lines of the file have errors. Correct them or leave them out: the file is published as a whole.");
    case "knowledge_draft_whole":
      return t("react.knowledge.error_draft_whole", "This draft is published as a whole.");
    case "knowledge_description_whole":
      return t("react.knowledge.error_whole", "A system description is published as a whole. Correct the card, or discard the draft.");
    case "knowledge_base_archived":
      return t("react.knowledge.error_archived", "This knowledge base is archived.");
    case "knowledge_base_read_only":
      return t("react.knowledge.error_read_only", "This knowledge base comes with an extension, so it cannot be changed here.");
    case "knowledge_base_workflow_only":
      return t("react.knowledge.error_workflow_only", "Only workflows change the cards of this knowledge base. Change the data in the system it comes from.");
    case "knowledge_permission_missing":
      return t("react.knowledge.error_permission", "Your role does not allow this.");
    case "knowledge_owner_unknown":
      return t("react.knowledge.error_owner", "This person has no access to this company any more. Choose another one.");
    case "knowledge_batch_older":
      return t("react.knowledge.error_older", "The file of this draft is older than some published cards. Open the draft and confirm that the file is right.");
    case "knowledge_proposal_not_found":
      return t("react.knowledge.error_proposal", "Someone has already decided about this. Reload the page.");
    case "knowledge_links_not_found":
      return t("react.knowledge.error_links", "Someone has already deleted or replaced these links. Reload the page.");
    case "knowledge_template_not_found":
      return t("react.knowledge.error_structure", "This structure is not available any more. Choose another one, or none.");
    case "knowledge_site_not_found":
      return t("react.knowledge.error_site", "Someone has already deleted this key.");
    case "knowledge_site_invalid":
      return fieldProblems(error)[0]?.code === "closed"
        ? t("react.knowledge.error_site_closed", "A website can only read knowledge bases that all employees can read. One you chose was closed meanwhile.")
        : serverText(error, t);
    case "knowledge_filter_invalid":
      return t("react.knowledge.error_filter", "One of the filters cannot be used. Clear the filters and try again.");
    case "knowledge_cursor_invalid":
    case "knowledge_cursor_expired":
      return t("react.knowledge.error_cursor", "This list is out of date. Reload the page.");
    case "knowledge_read_not_recorded":
      return t("react.knowledge.error_not_recorded", "This read could not be recorded, so it was refused. Try again.");
    default:
      return serverText(error, t);
  }
}

export const basePath = (baseId: string) => `/knowledge/${encodeURIComponent(baseId)}`;
export const filesPath = (baseId: string) => `${basePath(baseId)}/files`;
export const typesPath = (baseId: string) => `${basePath(baseId)}/types`;
export const typePath = (baseId: string, typeId: string) => `${typesPath(baseId)}/${encodeURIComponent(typeId)}`;
export const sitesPath = "/knowledge/sites";
export const relationKindsPath = "/knowledge/relation-kinds";
export const relationKindPath = (kind: string) => `${relationKindsPath}/${encodeURIComponent(kind)}`;
/** The window for files; with a draft, for its corrected lines, and for the version the person looks at. */
export const importPath = (baseId: string, draft?: { id: string; revision: number }) =>
  `${basePath(baseId)}/import${draft ? `?draft=${encodeURIComponent(draft.id)}&revision=${draft.revision}` : ""}`;
export const cardPath = (baseId: string, cardId: string) => `${basePath(baseId)}/cards/${encodeURIComponent(cardId)}`;
export const draftPath = (baseId: string, draftId: string) => `${basePath(baseId)}/drafts/${encodeURIComponent(draftId)}`;
