import { fetchJson } from "@/lib/http/client";

/** Company knowledge bases (ADR 0086): `core/entrypoints/api/knowledge_base.py`. */
const ROOT = "/api/knowledge-bases";

export type Audience = "all_employees" | "operators" | "administrators";

/** What a base holds and what it belongs to. They guide an agent and give no access. */
export type BaseKind = "general" | "system" | "catalogue";
export type BelongsTo = "company" | "workspace" | "project";
export type Place = { id: string; name: string; workspace_id?: string | null };
export type Places = Record<"workspace" | "project", Place[]>;

export type FieldKind =
  | "text"
  | "long_text"
  | "number"
  | "date"
  | "choice"
  | "choices"
  | "yes_no"
  | "link"
  | "email"
  | "group"
  | "rows";
export type FieldSettings = { search: boolean; meaning: boolean; filter: boolean; sort: boolean; import_key: boolean };

export type TypeField = FieldSettings & {
  key: string;
  label: string;
  kind: FieldKind;
  required: boolean;
  options: string[];
  fields: TypeField[];
  /** Only a field of the standard: what to write, and choices by the words people read. */
  hint?: string;
  option_labels?: Record<string, string>;
  /** The same field as an input of the operator form. */
  form_kind: string;
  widget: string;
  /** Empty when the list cannot be filtered by it. */
  filter_type: "" | "search" | "number_range" | "date_range" | "boolean" | "choice" | "choice_multi";
  column: boolean;
};

/** What the list of a type shows. A field is named `f.<key>`. */
export type CardListSettings = { columns: string[]; filters: string[]; sort: string };

export type CardType = {
  id: string;
  name: string;
  revision: number;
  card_count: number;
  fields: TypeField[];
  list: CardListSettings & { chosen: boolean };
  /** Only for administrators: fields taken out while cards had values in them. */
  removed_fields?: TypeField[];
};

/** What is possible for a kind of field, and what a new one starts with. */
export type FieldKindRules = {
  kind: FieldKind;
  filter: boolean;
  sort: boolean;
  column: boolean;
  search: boolean;
  meaning: boolean;
  filter_default: boolean;
  sort_default: boolean;
};

/** What was studied, as the folder of a system description says it. */
export type SystemManifest = {
  standard: string;
  system: string;
  environment: string;
  revision: string;
  studied_on: string;
  covered: string[];
  not_covered: string[];
};
/** A type of card that the standard of system descriptions fixes. */
export type StandardType = { type: string; name: string; text: { label: string; hint: string }; fields: TypeField[] };
/** What a base of the kind "system" says about its description. */
export type SystemDescription = {
  /** Every version of the standard, the newest last. */
  standards: { version: string; types: StandardType[] }[];
  manifest: SystemManifest | null;
  card_id: string | null;
  published_at: string | null;
};

export type FieldInput = Partial<FieldSettings> & {
  key: string;
  label: string;
  kind: FieldKind;
  required: boolean;
  options?: string[];
  fields?: FieldInput[];
};
export type TypeInput = { name: string; fields: FieldInput[]; list: CardListSettings | null; revision?: number; confirmed?: boolean };

/** A card type a kind of link asks for. */
export type KindType = { id: string; name: string; base_id: string; base_name: string };
/** What a link says: a built-in kind, by its code, or one of the company, by its ID. */
export type RelationKind = {
  kind: string;
  name: string;
  /** As it reads from the card the link leads to; empty when it reads the same. */
  reverse_name: string;
  meaning: string;
  from_types: KindType[];
  to_types: KindType[];
  built_in: boolean;
  hidden: boolean;
  revision: number;
  /** Only for administrators. */
  link_count?: number;
};
export type RelationKindInput = {
  name: string;
  reverse_name: string;
  meaning: string;
  from_types: string[];
  to_types: string[];
  hidden: boolean;
  revision?: number;
};
/** Cards linked to one card. `kinds` has one for every step, or one for each. */
export type LinkedTo = { card_id: string; kinds: string[]; hops: number };

export type KnowledgeBase = {
  id: string;
  name: string;
  description: string;
  language: string;
  audience: Audience;
  status: "active" | "archived";
  read_only: boolean;
  /** What an administrator allows workflows to do with the base. */
  workflow_read: boolean;
  workflow_update: boolean;
  owner_name: string;
  kind: BaseKind;
  belongs_to: BelongsTo;
  /** Empty for the whole company, and once the workspace or project was deleted. */
  place_id: string | null;
  place_name: string;
  card_count: number;
  updated_at: string;
  /** Only for administrators. */
  owner_user_id?: string | null;
  warnings?: string[];
};

export type KnowledgeBaseDetail = KnowledgeBase & {
  categories: string[];
  tags: string[];
  types: CardType[];
  relation_kinds: RelationKind[];
  system?: SystemDescription;
  /** Only for administrators. */
  field_kinds?: FieldKindRules[];
};

export type Person = { id: string; name: string; username: string; role: string };

export type SearchState = {
  state: "on" | "off" | "unavailable";
  waiting: number;
  languages: string[];
  can_manage: boolean;
};

export type BasesView = { bases: KnowledgeBase[]; people: Person[]; places: Places; search: SearchState };

/** A name and an address, or a document stored in the base with its version and the place in it. */
export type Source = {
  title: string;
  url: string;
  file_id?: string;
  version?: number;
  page?: number;
  sheet?: string;
  row?: number;
  /** What the server adds for reading. */
  latest_version?: number;
  removed?: boolean;
  admins_only?: boolean;
  can_open?: boolean;
  content_type?: string;
  size_bytes?: number;
  added_by?: string;
  added_at?: string;
  arrived_via?: string;
};

export type FileVersion = {
  version: number;
  file_name: string;
  content_type: string;
  size_bytes: number;
  document_date: string | null;
  arrived_via: string;
  /** Only for administrators: the run that brought it. */
  job_id: string | null;
  added_by: string;
  added_at: string;
  card_count: number;
  /** When it is removed because no card uses it; null while it is needed. */
  removed_after: string | null;
};
export type KnowledgeFile = {
  file_id: string;
  name: string;
  admins_only: boolean;
  latest_version: number;
  can_open: boolean;
  card_count: number;
  older_card_count: number;
  versions: FileVersion[];
};
export type FilesView = {
  files: KnowledgeFile[];
  unused_days: number;
  can_add_version: boolean;
  /** Only for administrators. */
  size_bytes?: { total: number; earlier_versions: number; unused: number };
  /** The file storage is on this server, so its copies are up to the company. */
  own_copies?: boolean;
};
export type StoredFile = Pick<FileVersion, "version" | "content_type" | "size_bytes" | "added_by" | "added_at"> & {
  file_id: string;
  name: string;
  admins_only: boolean;
  latest_version: number;
  /** The base had this content already, so nothing was stored. */
  repeated: boolean;
  /** The stored document was open to every reader, and this upload closed it. */
  closed_now?: boolean;
};
export type FileCard = { card_id: string; card_key: string; title: string; version: number; newer_version: number | null; published: boolean };
export type NewFileInput = { file: File; fileId?: string; separate?: boolean; adminsOnly?: boolean; documentDate?: string };
/** `relation` is how the link reads, for showing it. */
export type CardRelation = { kind: string; relation?: string; card_id: string; title?: string };

export type LinkedWorkflow = { workflow_id: string; name: string; missing: boolean };
export type FieldValues = Record<string, unknown>;

/** The described part of a card. `absent` is about a thing the system no longer has:
 * "marked" waits for its owner, "kept" was decided. */
export type CardStandard = {
  version: string;
  type: string;
  name: string;
  absent: "" | "marked" | "kept";
  fields: FieldValues;
  /** Only on the card of the system. */
  manifest?: SystemManifest;
};

/** What an author writes. */
export type CardContent = {
  title: string;
  description: string;
  sources: Source[];
  categories: string[];
  tags: string[];
  type_id: string;
  /** The name of the type, for reading. */
  entity_type: string;
  /** Values by the key of the field. */
  fields: FieldValues;
  /** Only on a card of a system description. */
  standard?: CardStandard;
  /** The workflows the card explains. */
  workflows: LinkedWorkflow[];
  review_by: string;
  valid_from: string;
  valid_to: string;
  relations: CardRelation[];
};

export type CardListItem = {
  card_id: string;
  card_key: string;
  title: string;
  summary: string;
  categories: string[];
  tags: string[];
  type_id: string;
  entity_type: string;
  fields: FieldValues;
  standard?: Omit<CardStandard, "fields" | "manifest">;
  review_by: string;
  notices: string[];
  revision: number;
  owner_name: string;
  published_at: string;
};

export type CardPage = {
  total: number;
  cards: CardListItem[];
  next_cursor: string | null;
  linked_to?: LinkedTo & { title: string; path: string };
};

export type LinkedCard = {
  relation: string;
  card_id: string;
  base_id: string;
  base_name: string;
  title: string;
  path: string;
};
/** The card has more links of a kind than it is shown with. */
export type MoreLinks = { relation: string; base_id: string; base_name: string; total: number; linked_to: LinkedTo };
export type LinkTarget = { card_id: string; base_id: string; base_name: string; title: string; entity_type: string };

export type CardView = {
  status: "current" | "replaced";
  base_id: string;
  base_name: string;
  card_id: string;
  card_key: string;
  revision: number;
  current_revision: number;
  owner_name: string;
  owner_user_id?: string | null;
  published_at: string;
  notices: string[];
  relations: LinkedCard[];
  more_relations?: MoreLinks[];
} & Omit<CardContent, "relations">;

export type CardRevision = {
  revision: number;
  current: boolean;
  author: string;
  published_by: string;
  published_at: string;
  arrived_via: string;
  content: CardContent;
};

export type CardHistory = {
  card_id: string;
  card_key: string;
  published_revision: number | null;
  owner_user_id: string | null;
  revisions: CardRevision[];
};

export type DraftSummary = {
  id: string;
  base_id: string;
  base_name: string;
  status: "open" | "submitted" | "returned";
  revision: number;
  author: string;
  arrived_via: string;
  comment: string;
  updated_at: string;
  card_count: number;
  first_title: string;
};

export type FieldProblem = { path: string; code: string; message: string };

export type DraftCard = {
  card_id: string;
  card_key: string;
  owner_user_id: string | null;
  base_revision: number;
  published_revision: number;
  conflict: boolean;
  change: "new" | "changed" | "unchanged";
  content: CardContent;
  published: CardContent | null;
  errors: FieldProblem[];
};

/** A kind of link that came with the draft and waits for an administrator. */
export type ProposedKind = Pick<RelationKind, "kind" | "name" | "reverse_name" | "meaning"> & { link_count: number };
export type Draft = Omit<DraftSummary, "card_count" | "first_title"> & { can_publish: boolean; cards: DraftCard[]; proposals: { relation_kinds: ProposedKind[] } };

export type SavedDraft = { draft_id: string; revision: number; status: string; cards: { card_id: string }[] };
export type Publication = { cards: { card_id: string; revision: number; change: string }[] };

export type CardInput = Partial<Omit<CardContent, "relations" | "workflows" | "type_id" | "sources" | "standard">> & {
  sources?: Partial<Source>[];
  standard?: Partial<CardStandard>;
  workflows?: string[];
  relations?: Pick<CardRelation, "kind" | "card_id">[];
  card_id?: string;
  card_key?: string;
  owner_user_id?: string;
  base_revision?: number;
};

/** The text files of a folder by their path, or a ZIP file as base64. */
export type SystemFolder = { files?: Record<string, string>; archive?: string };
export type FolderProblem = { file: string; field: string; code: string; message: string; level: "error" | "warning" };
export type ImportedCard = {
  card_key: string;
  title: string;
  type: string;
  change: "new" | "changed" | "unchanged" | "absent" | "kept";
  /** Somebody changed the published card here since the last import. */
  corrected_here: boolean;
};
export type SystemImport = {
  ready: boolean;
  standard: string;
  manifest: Partial<SystemManifest>;
  problems: FolderProblem[];
  /** What to add to follow the newest version of the standard. */
  upgrade: FolderProblem[];
  cards: ImportedCard[];
  to_save: number;
  replaces_draft: string | null;
  draft_id: string | null;
};

export type SearchHit = {
  card_id: string;
  base_id: string;
  base_name: string;
  title: string;
  path: string;
  notices: string[];
  passage: { heading: string; text: string };
  /** What the list of the card's type shows, with the values of this card. */
  columns: (TypeField & { value: unknown })[];
};

export type SearchAnswer = {
  status: "found" | "not_found";
  /** The search looked only at a part of the cards. */
  narrowed: boolean;
  results: SearchHit[];
  warnings: { code: string; message: string }[];
};

export type CardReport = {
  id: string;
  base_id: string;
  base_name: string;
  card_id: string;
  title: string;
  message: string;
  reported_by: string;
  created_at: string;
};

export type Question = { id: string; question: string; times: number; last_asked_at: string };

export type DraftRef = { draftId?: string; expectedRevision?: number };

function send<T>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown, headers?: Record<string, string>): Promise<T> {
  return fetchJson<T>(`${ROOT}${path}`, { method, ...(headers ? { headers } : {}), ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
}

const of = (baseId: string) => `/${encodeURIComponent(baseId)}`;
const ofCard = (baseId: string, cardId: string) => `${of(baseId)}/cards/${encodeURIComponent(cardId)}`;
const ofDraft = (baseId: string, draftId: string) => `${of(baseId)}/drafts/${encodeURIComponent(draftId)}`;

export const fetchBases = (archived = false) => fetchJson<BasesView>(`${ROOT}${archived ? "?archived=true" : ""}`);
export const fetchBase = (baseId: string) => fetchJson<KnowledgeBaseDetail>(`${ROOT}${of(baseId)}`);
export const createBase = (values: Record<string, unknown>) => send<KnowledgeBase>("POST", "", values);
export const updateBase = (baseId: string, values: Record<string, unknown>) => send<KnowledgeBase>("PATCH", of(baseId), values);
/** A workflow with a step that names the base. */
export type WorkflowUse = { workflow_id: string; name: string; reads: boolean; updates: boolean };
export type WorkflowAccess = { read: boolean; update: boolean; workflows: WorkflowUse[] };
export const fetchWorkflowAccess = (baseId: string) => fetchJson<WorkflowAccess>(`${ROOT}${of(baseId)}/workflow-access`);
export const saveWorkflowAccess = (baseId: string, values: { read: boolean; update: boolean }) => send<WorkflowAccess>("PUT", `${of(baseId)}/workflow-access`, values);
/** A run that read or published a card. */
export type CardRun = { job_id: string; step_id: string; action: string; revision: number; used_at: string; status: string; workflow_id: string; workflow_name: string };
export const fetchCardRuns = (baseId: string, cardId: string) => fetchJson<{ runs: CardRun[]; more: boolean }>(`${ROOT}${ofCard(baseId, cardId)}/runs`);
export const deleteBase = (baseId: string) => send<unknown>("DELETE", of(baseId));
export const archiveBase = (baseId: string, archived: boolean) => send<unknown>("POST", `${of(baseId)}/archive`, { archived });
export const transferCards = (baseId: string, from: string, to: string) =>
  send<{ transferred: number }>("POST", `${of(baseId)}/transfer`, { from_user_id: from || null, to_user_id: to });
export const exportUrl = (baseId: string, format: "csv" | "markdown" | "folder") => `${ROOT}${of(baseId)}/export?format=${format}`;

/** The filters of a search: a type, a category, a tag and `f.<key>` of the type's fields. */
export function searchKnowledge(query: string, baseId = "", filters: Record<string, string | string[]> = {}, linked: LinkedTo | null = null) {
  const fields = Object.entries(filters).filter(([key]) => key.startsWith("f."));
  return send<SearchAnswer>("POST", "/search", {
    query,
    base_ids: baseId ? [baseId] : [],
    entity_type: filters.entity_type ?? "",
    category: filters.category ?? "",
    tags: [filters.tag ?? []].flat().filter(Boolean),
    fields: Object.fromEntries(fields.map(([key, value]) => [key.slice(2), value])),
    ...(linked ? { linked_to: linked } : {}),
  });
}

export const fetchRelationKinds = () => fetchJson<{ kinds: RelationKind[]; types?: KindType[] }>(`${ROOT}/relation-kinds`);
export const createRelationKind = (values: RelationKindInput) => send<RelationKind>("POST", "/relation-kinds", values);
export const updateRelationKind = (kind: string, values: RelationKindInput) => send<RelationKind>("PATCH", `/relation-kinds/${encodeURIComponent(kind)}`, values);
export const deleteRelationKind = (kind: string) => send<unknown>("DELETE", `/relation-kinds/${encodeURIComponent(kind)}`);
export const fetchLinkTargets = (baseId: string, kind: string, text: string) =>
  fetchJson<{ cards: LinkTarget[] }>(`${ROOT}${of(baseId)}/link-targets?${new URLSearchParams({ kind, text })}`);

export const createType = (baseId: string, values: TypeInput) => send<CardType>("POST", `${of(baseId)}/types`, values);
export const updateType = (baseId: string, typeId: string, values: TypeInput) =>
  send<CardType>("PATCH", `${of(baseId)}/types/${encodeURIComponent(typeId)}`, values);
export const deleteType = (baseId: string, typeId: string) => send<unknown>("DELETE", `${of(baseId)}/types/${encodeURIComponent(typeId)}`);
export const fetchReview = () => fetchJson<{ drafts: DraftSummary[]; reports: CardReport[] }>(`${ROOT}/review`);
export const fetchUnanswered = () => fetchJson<{ questions: Question[] }>(`${ROOT}/unanswered`);
export const forgetQuestion = (id: string) => send<unknown>("DELETE", `/unanswered/${encodeURIComponent(id)}`);

export function fetchCards(baseId: string, filters: Record<string, string | string[]>, cursor = ""): Promise<CardPage> {
  const query = new URLSearchParams();
  // A list of values is one parameter repeated.
  Object.entries({ ...filters, cursor }).forEach(([key, value]) => [value].flat().filter(Boolean).forEach((item) => query.append(key, item)));
  return fetchJson<CardPage>(`${ROOT}${of(baseId)}/cards?${query}`);
}
export const fetchWithdrawn = (baseId: string) =>
  fetchJson<{ cards: { card_id: string; card_key: string; title: string }[] }>(`${ROOT}${of(baseId)}/cards?withdrawn=true`);
export const fetchCard = (baseId: string, cardId: string, revision = "") =>
  fetchJson<CardView>(`${ROOT}${ofCard(baseId, cardId)}${revision ? `?revision=${encodeURIComponent(revision)}` : ""}`);
export const fetchHistory = (baseId: string, cardId: string) => fetchJson<CardHistory>(`${ROOT}${ofCard(baseId, cardId)}/revisions`);
export const reportCard = (baseId: string, cardId: string, message: string) =>
  send<unknown>("POST", `${ofCard(baseId, cardId)}/report`, { message });
export const resolveReports = (baseId: string, cardId: string) => send<unknown>("DELETE", `${ofCard(baseId, cardId)}/report`);
export const unpublishCard = (baseId: string, cardId: string) => send<unknown>("POST", `${ofCard(baseId, cardId)}/unpublish`);
export const restoreCard = (baseId: string, cardId: string, revision?: number) =>
  send<unknown>("POST", `${ofCard(baseId, cardId)}/restore`, { revision: revision ?? null });
export const eraseCard = (baseId: string, cardId: string, withFiles = false) =>
  send<unknown>("DELETE", `${ofCard(baseId, cardId)}${withFiles ? "?with_files=true" : ""}`);

const ofFile = (baseId: string, fileId: string) => `${of(baseId)}/files/${encodeURIComponent(fileId)}`;
export const fetchFiles = (baseId: string) => fetchJson<FilesView>(`${ROOT}${of(baseId)}/files`);
export const fetchFileCards = (baseId: string, fileId: string) => fetchJson<{ cards: FileCard[]; latest_version: number }>(`${ROOT}${ofFile(baseId, fileId)}/cards`);
export const fileUrl = (baseId: string, fileId: string, version: number) => `${ROOT}${ofFile(baseId, fileId)}/versions/${version}`;
export function addFile(baseId: string, input: NewFileInput): Promise<StoredFile> {
  const body = new FormData();
  body.append("file", input.file);
  body.append("file_id", input.fileId ?? "");
  body.append("separate", String(Boolean(input.separate)));
  body.append("admins_only", String(Boolean(input.adminsOnly)));
  body.append("document_date", input.documentDate ?? "");
  return fetchJson<StoredFile>(`${ROOT}${of(baseId)}/files`, { method: "POST", body });
}
export const setFileAccess = (baseId: string, fileId: string, adminsOnly: boolean) => send<unknown>("PATCH", ofFile(baseId, fileId), { admins_only: adminsOnly });
export const deleteFile = (baseId: string, fileId: string) => send<unknown>("DELETE", ofFile(baseId, fileId));
/** The documents of one card, and how many other cards need each of them. */
export const fetchCardFiles = (baseId: string, cardId: string) =>
  fetchJson<{ files: { file_id: string; name: string; other_cards: number }[] }>(`${ROOT}${ofCard(baseId, cardId)}/files`);

const cardsBody = (cards: CardInput[], draft: DraftRef) => ({
  cards,
  draft_id: draft.draftId ?? null,
  expected_revision: draft.expectedRevision ?? null,
});
/** What the folder would change; with `save` it becomes a draft. */
export const importSystem = (baseId: string, folder: SystemFolder, save: boolean) =>
  send<SystemImport>("POST", `${of(baseId)}/import`, { ...folder, save });
/** `attempt` names one save: repeated after a lost answer, it finds the draft it made. */
export const saveDraft = (baseId: string, cards: CardInput[], draft: DraftRef, attempt: string) =>
  send<SavedDraft>("POST", `${of(baseId)}/drafts`, cardsBody(cards, draft), { "Idempotency-Key": attempt });
export const publishCards = (baseId: string, cards: CardInput[], draft: DraftRef = {}) =>
  send<Publication>("POST", `${of(baseId)}/publish`, cardsBody(cards, draft));
export const fetchMyDrafts = (baseId: string) => fetchJson<{ drafts: DraftSummary[] }>(`${ROOT}${of(baseId)}/drafts`);
export const fetchDraft = (baseId: string, draftId: string) => fetchJson<Draft>(`${ROOT}${ofDraft(baseId, draftId)}`);
export const submitDraft = (baseId: string, draftId: string, revision: number) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/submit`, { expected_revision: revision });
export const discardDraft = (baseId: string, draftId: string) => send<unknown>("POST", `${ofDraft(baseId, draftId)}/discard`);
export const returnDraft = (baseId: string, draftId: string, revision: number, comment: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/return`, { expected_revision: revision, comment });
export const removeDraftCard = (baseId: string, draftId: string, revision: number, cardId: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/remove-card`, { expected_revision: revision, card_id: cardId });
/** Confirms the proposed kind, or gives its links the one named instead. */
export const decideProposedKind = (baseId: string, draftId: string, revision: number, kind: string, replaceWith: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/relation-kinds/${encodeURIComponent(kind)}`, { expected_revision: revision, replace_with: replaceWith });
export const publishDraft = (baseId: string, draftId: string, revision: number) =>
  send<Publication>("POST", `${ofDraft(baseId, draftId)}/publish`, { expected_revision: revision });
