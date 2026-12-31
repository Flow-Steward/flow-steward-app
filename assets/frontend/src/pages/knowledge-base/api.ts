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
  /** Where to look when the description is brought up to date. */
  studied_from?: { kind: string; place: string; version?: string; seen_on?: string }[];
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
/** The taxonomies of one base that a type uses. */
export type TaxonomyChoice = { base_id: string; revision: number; ids: string[]; restrict_ids?: string[] };
export type TypeInput = { taxonomies?: TaxonomyChoice[]; name: string; fields: FieldInput[]; list: CardListSettings | null; revision?: number; confirmed?: boolean };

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
  passage_chars?: number;
  context_chars?: number;
  id: string;
  name: string;
  description: string;
  language: string;
  audience: Audience;
  status: "active" | "archived";
  read_only: boolean;
  /** Who publishes a base that comes with an extension; empty for one of the company. */
  publisher?: string;
  extension_version?: string;
  /** What an administrator allows workflows to do with the base. */
  workflow_read: boolean;
  workflow_update: boolean;
  /** Its cards come from another system: people and assistants cannot change them. */
  workflow_only?: boolean;
  /** When a workflow last brought it up to date, also when nothing had changed. */
  filled_at?: string | null;
  owner_name: string;
  kind: BaseKind;
  belongs_to: BelongsTo;
  /** Empty for the whole company, and once the workspace or project was deleted. */
  place_id: string | null;
  place_name: string;
  /** The published card of the system the base describes. */
  system_card?: { card_id: string; card_key: string } | null;
  card_count: number;
  updated_at: string;
  /** Only for administrators. */
  owner_user_id?: string | null;
  warnings?: string[];
};

/** Whether people write its cards here. Those of an extension and of another system are kept there. */
export const takesCards = (base: Pick<KnowledgeBase, "status" | "read_only" | "workflow_only">) =>
  base.status === "active" && !base.read_only && !base.workflow_only;

/** A category or a tag with the number of cards that have it. */
export type CountedLabel = { name: string; cards: number };

export type Taxonomy = {
  id: string;
  name: string;
  /** Types that use it, of any base. */
  type_ids: string[];
  terms: string[];
  /** Every card of the base that keeps it, beside the named types of other bases. */
  all_types?: boolean;
  /** Every card of every base. */
  all_bases?: boolean;
};
export type Taxonomies = { revision: number; groups: Taxonomy[]; tags: string[]; categories_managed?: boolean; tags_managed?: boolean };
export type TermChange = { all_types?: boolean; all_bases?: boolean; operation?: "delete"; target_group_id?: string; kind: "group" | "category" | "tag"; name: string; old?: string; type_ids?: string[]; group_id?: string };

export type KnowledgeBaseDetail = KnowledgeBase & {
  taxonomy?: Taxonomies;
  /** The tree, every branch after the one it belongs to. */
  categories: CountedLabel[];
  more_categories: number;
  /** The categories its structure offered, beside those that its cards use. */
  starting_categories?: string[];
  /** The most used ones. */
  tags: CountedLabel[];
  more_tags: number;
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
  /** On cards of a publisher: when the text was checked, and what it is right for. */
  verified_on?: string;
  applies_to?: string;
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
  /** Said when the list was asked for the cards that wait in drafts too. */
  state?: CardState;
  draft?: CardDraft | null;
};

export type CardState = "draft" | "changed" | "published";
/** The draft a listed card waits in. */
export type CardDraft = Pick<DraftSummary, "id" | "revision" | "status" | "author" | "arrived_via"> & {
  /** The card was published again after this version was begun. */
  conflict: boolean;
  incomplete: boolean;
};
/** A card that waits, in the version of its draft that was on the page. */
export type WaitingCard = { card_id: string; title: string; draft_id: string; draft_revision: number };

export type CardPage = {
  total: number;
  /** So many of them wait in drafts. */
  waiting?: number;
  cards: CardListItem[];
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
/** What data links to a card: one kind of link and one base, strongest first. */
export type ComputedLinks = {
  relation: string;
  base_id: string;
  base_name: string;
  total: number;
  calculated_at: string;
  linked_to: LinkedTo;
  cards: { card_id: string; title: string; strength: number; cases: number; path: string }[];
};
/** One calculation: the links a workflow or an assistant counted. */
/** A key with which a website or another system of the company reads the bases it names. */
export type KnowledgeSite = {
  id: string;
  name: string;
  /** For a system that only employees use: it may open closed bases. */
  internal: boolean;
  /** `open` is false for a base the key does not open any more. */
  bases: { id: string; name: string; open: boolean }[];
  active: boolean;
  created_at: string;
  last_used_at: string | null;
};

export type ComputedSet = {
  id: string;
  base_name: string;
  to_base_name: string;
  relation: string;
  workflow_id: string;
  workflow_name: string;
  author: string;
  note: string;
  counts: { links: number; cards: number; unknown: number; wrong_type: number; weaker: number };
  calculated_at: string;
  /** The strongest links, while the set waits for an administrator. */
  links?: { source: string; target: string; strength: number; cases: number }[];
};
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
  computed_relations?: ComputedLinks[];
  /** The workflow that replaces the text when its source changes. */
  updated_by?: UpdatedBy | null;
} & Omit<CardContent, "relations">;

export type UpdatedBy = { workflow_id: string; name: string };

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
  updated_by?: UpdatedBy | null;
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
  created_at?: string;
  updated_at: string;
  card_count: number;
  first_title: string;
  gone_count?: number;
  /** Its cards are published or thrown away only together. */
  whole?: boolean;
  /** What has to be settled about the draft before its cards can be published. */
  questions?: number;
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
/** A type of cards the assistant proposed, because none of the base fitted. */
export type ProposedType = Pick<CardType, "name" | "fields"> & { type_id: string; card_count: number };
/** A line of the file that is not a card of the draft, because something in it is wrong. */
export type FileLine = { line: number; card_key: string; title: string; errors: FieldProblem[] };
/** What the draft knows about the file of prepared cards it was filled from. */
export type FileBatch = {
  /** Lines that say what is published already; they are not in the draft. */
  unchanged: number;
  exported_on: string;
  problems: FileLine[];
  /** Published cards of the same types that the file does not name. */
  missing_count: number;
  missing: { card_id: string; title: string }[];
  /** Cards that were published after the date of the file. */
  older_cards: number;
};
export type Draft = Omit<DraftSummary, "first_title" | "gone_count"> & {
  can_publish: boolean;
  /** Some of its cards, while the others stay in the draft. */
  can_publish_part?: boolean;
  can_remove_cards?: boolean;
  counts: Record<DraftCard["change"], number>;
  /** One page of the draft; the cards that need attention come first. */
  cards: DraftCard[];
  batch: FileBatch | null;
  proposals: { relation_kinds: ProposedKind[]; types: ProposedType[] };
  /** Published cards whose records are gone from the source: publishing unpublishes them. */
  gone?: { card_id: string; title: string }[];
  /** So many are gone at once that a person has to look. */
  held?: boolean;
};
/** What a file of prepared cards made. Without a draft, the base says the same already. */
export type LoadedFile = { draft_id: string | null; cards: Record<DraftCard["change"], number>; error_count: number };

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
  seen: SeenImport;
  draft_id: string | null;
};
/** What the check showed, for the server to compare: the folder, the draft that would be replaced, and the changes. */
export type SeenImport = { draft: { draft_id: string; revision: number; status: string } | "none"; changes: string; folder: string };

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

export type ManagementBase = Pick<KnowledgeBase, "id" | "name" | "read_only"> & {
  taxonomy: Taxonomies;
  types: (Pick<CardType, "id" | "name" | "card_count"> & { fields: { label: string }[] })[];
};
export const fetchManagementStructure = () => fetchJson<{ bases: ManagementBase[] }>(`${ROOT}/structure`);
export const fetchBases = (archived = false) => fetchJson<BasesView>(`${ROOT}${archived ? "?archived=true" : ""}`);
export const fetchBase = (baseId: string) => fetchJson<KnowledgeBaseDetail>(`${ROOT}${of(baseId)}`);
export const changeTaxonomy = (baseId: string, revision: number, change: TermChange) =>
  send<Taxonomies>("PATCH", `${of(baseId)}/taxonomy`, { revision, ...change });
export const fetchTags = (baseId: string, text: string) => fetchJson<{ tags: CountedLabel[]; more_tags: number }>(`${ROOT}${of(baseId)}/tags?${new URLSearchParams({ text })}`);
/** Types and categories that an installed extension offers for a new base. */
export type BaseStructure = {
  extension_id: string;
  template_id: string;
  publisher: string;
  name: string;
  description: string;
  kind: BaseKind;
  types: { name: string; fields: string[] }[];
  categories: string[];
};
export const fetchStructures = () => fetchJson<{ templates: BaseStructure[] }>(`${ROOT}/templates`);
export const createBase = (values: Record<string, unknown>) => send<KnowledgeBase>("POST", "", values);
export const updateBase = (baseId: string, values: Record<string, unknown>) => send<KnowledgeBase>("PATCH", of(baseId), values);
/** A workflow with a step that names the base. */
export type WorkflowUse = { workflow_id: string; name: string; reads: boolean; updates: boolean };
/** What people did to the cards before only workflows change them. */
export type CardsOfPeople = { corrected: number; withdrawn: number; own: number };
export type WorkflowAccess = { read: boolean; update: boolean; only?: boolean; workflows: WorkflowUse[]; cards_of_people?: CardsOfPeople };
export const fetchWorkflowAccess = (baseId: string) => fetchJson<WorkflowAccess>(`${ROOT}${of(baseId)}/workflow-access`);
/** A run that read or published a card. */
export type CardRun = { job_id: string; step_id: string; action: string; revision: number; used_at: string; status: string; workflow_id: string; workflow_name: string };
export const fetchCardRuns = (baseId: string, cardId: string) => fetchJson<{ runs: CardRun[]; more: boolean }>(`${ROOT}${ofCard(baseId, cardId)}/runs`);
/** To Trash. */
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

export const fetchRelationKinds = () => fetchJson<{ kinds: RelationKind[]; types?: KindType[]; computed_links?: ComputedSet[] }>(`${ROOT}/relation-kinds`);
export const createRelationKind = (values: RelationKindInput) => send<RelationKind>("POST", "/relation-kinds", values);
export const updateRelationKind = (kind: string, values: RelationKindInput) => send<RelationKind>("PATCH", `/relation-kinds/${encodeURIComponent(kind)}`, values);
export const deleteRelationKind = (kind: string) => send<unknown>("DELETE", `/relation-kinds/${encodeURIComponent(kind)}`);
export const fetchLinkTargets = (baseId: string, kind: string, text: string) =>
  fetchJson<{ cards: LinkTarget[] }>(`${ROOT}${of(baseId)}/link-targets?${new URLSearchParams({ kind, text })}`);

export const createType = (baseId: string, values: TypeInput) => send<CardType>("POST", `${of(baseId)}/types`, values);
export const updateType = (baseId: string, typeId: string, values: TypeInput) =>
  send<CardType>("PATCH", `${of(baseId)}/types/${encodeURIComponent(typeId)}`, values);
export const deleteType = (baseId: string, typeId: string) => send<unknown>("DELETE", `${of(baseId)}/types/${encodeURIComponent(typeId)}`);
export const confirmComputedSet = (id: string) => send<unknown>("POST", `/computed-links/${encodeURIComponent(id)}/confirm`);
export const deleteComputedSet = (id: string) => send<unknown>("DELETE", `/computed-links/${encodeURIComponent(id)}`);
export const fetchSites = () => fetchJson<{ sites: KnowledgeSite[] }>(`${ROOT}/sites`);
export const createSite = (values: { name: string; base_ids: string[]; internal: boolean }) => send<KnowledgeSite & { secret: string }>("POST", "/sites", values);
export const deleteSite = (id: string) => send<unknown>("DELETE", `/sites/${encodeURIComponent(id)}`);
export const fetchReview = () => fetchJson<{ drafts: DraftSummary[]; reports: CardReport[]; computed_links?: ComputedSet[] }>(`${ROOT}/review`);
export const fetchUnanswered = (page: number, perPage: number, search: string, frequency: string) => {
  const params = new URLSearchParams({ page: String(page), per_page: String(perPage) });
  if (search) params.set("search", search);
  if (frequency) params.set("frequency", frequency);
  return fetchJson<{ questions: Question[]; total: number }>(`${ROOT}/unanswered?${params}`);
};
export const dismissQuestions = (ids: string[]) => send<{ dismissed: number }>("POST", "/unanswered/dismiss", { ids });
export const forgetQuestion = (id: string) => send<unknown>("DELETE", `/unanswered/${encodeURIComponent(id)}`);

function cardsUrl(baseId: string, filters: Record<string, string | string[]>): string {
  const query = new URLSearchParams();
  // A list of values is one parameter repeated.
  Object.entries(filters).forEach(([key, value]) => [value].flat().filter(Boolean).forEach((item) => query.append(key, item)));
  return `${ROOT}${of(baseId)}/cards?${query}`;
}
export const fetchCards = (baseId: string, filters: Record<string, string | string[]>) => fetchJson<CardPage>(cardsUrl(baseId, filters));
/** Every card in a draft that fits the filters, by name only. */
export const fetchWaitingCards = (baseId: string, filters: Record<string, string | string[]>) =>
  fetchJson<{ cards: WaitingCard[] }>(cardsUrl(baseId, { ...filters, select: "true" }));
export const fetchWithdrawn = (baseId: string) =>
  fetchJson<{ cards: { card_id: string; card_key: string; title: string; revision: number }[] }>(`${ROOT}${of(baseId)}/cards?withdrawn=true`);
export const fetchCard = (baseId: string, cardId: string, revision = "") =>
  fetchJson<CardView>(`${ROOT}${ofCard(baseId, cardId)}${revision ? `?revision=${encodeURIComponent(revision)}` : ""}`);
export const fetchHistory = (baseId: string, cardId: string) => fetchJson<CardHistory>(`${ROOT}${ofCard(baseId, cardId)}/revisions`);
export const reportCard = (baseId: string, cardId: string, message: string) =>
  send<unknown>("POST", `${ofCard(baseId, cardId)}/report`, { message });
/** Closes the reports the person read; one that came since stays. */
export const resolveReports = (baseId: string, cardId: string, reports: string[]) =>
  send<unknown>("DELETE", `${ofCard(baseId, cardId)}/report?${new URLSearchParams(reports.map((id) => ["report", id]))}`);
export const unpublishCard = (baseId: string, cardId: string) => send<unknown>("POST", `${ofCard(baseId, cardId)}/unpublish`);
export const restoreCard = (baseId: string, cardId: string, revision?: number) =>
  send<unknown>("POST", `${ofCard(baseId, cardId)}/restore`, { revision: revision ?? null });
/** To Trash. `revision` is the last one the person saw; a text published since is not deleted unseen. */
export const deleteCard = (baseId: string, cardId: string, revision: number, withFiles = false) =>
  send<unknown>("DELETE", `${ofCard(baseId, cardId)}?revision=${revision}${withFiles ? "&with_files=true" : ""}`);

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
/** `version` is the latest one the person saw; a newer one is not lost unseen. */
export const deleteFile = (baseId: string, fileId: string, version: number) => send<unknown>("DELETE", `${ofFile(baseId, fileId)}?version=${version}`);
/** The documents of one card, and how many other cards need each of them. */
export const fetchCardFiles = (baseId: string, cardId: string) =>
  fetchJson<{ files: { file_id: string; name: string; other_cards: number }[] }>(`${ROOT}${ofCard(baseId, cardId)}/files`);

const cardsBody = (cards: CardInput[], draft: DraftRef) => ({
  cards,
  draft_id: draft.draftId ?? null,
  expected_revision: draft.expectedRevision ?? null,
});
/** What the folder would change. */
export const checkSystem = (baseId: string, folder: SystemFolder) => send<SystemImport>("POST", `${of(baseId)}/import`, folder);
/** Makes the draft of it, unless something changed since the check. */
export const importSystem = (baseId: string, folder: SystemFolder, seen: SeenImport) =>
  send<SystemImport>("POST", `${of(baseId)}/import`, { ...folder, save: true, seen });
/** `attempt` names one save: repeated after a lost answer, it finds the draft it made. */
export const saveDraft = (baseId: string, cards: CardInput[], draft: DraftRef, attempt: string) =>
  send<SavedDraft>("POST", `${of(baseId)}/drafts`, cardsBody(cards, draft), { "Idempotency-Key": attempt });
export const publishCards = (baseId: string, cards: CardInput[], draft: DraftRef = {}) =>
  send<Publication>("POST", `${of(baseId)}/publish`, cardsBody(cards, draft));
/** The unfinished drafts of a base: the person's own, and everybody's for an administrator. */
export const fetchDrafts = (baseId: string) => fetchJson<{ drafts: DraftSummary[] }>(`${ROOT}${of(baseId)}/drafts`);
/** With a card only that card of it. */
export const fetchDraft = (baseId: string, draftId: string, page: number, perPage: number, cardId = "") =>
  fetchJson<Draft>(`${ROOT}${ofDraft(baseId, draftId)}?${new URLSearchParams(cardId ? { card: cardId } : { limit: String(perPage), after: String((page - 1) * perPage) })}`);
/** A file with one prepared card in each line; with a draft, its corrected or further lines for
 * the version of it that the person looked at. */
export function loadCardsFile(baseId: string, file: File, draft?: { id: string; revision: string }): Promise<LoadedFile> {
  const body = new FormData();
  body.append("file", file);
  if (draft) {
    body.append("draft_id", draft.id);
    body.append("expected_revision", draft.revision);
  }
  return fetchJson<LoadedFile>(`${ROOT}${of(baseId)}/batches`, { method: "POST", body });
}
/** Adds the proposed type to the base, or gives its cards one the base has. */
export const decideProposedType = (baseId: string, draftId: string, revision: number, typeId: string, replaceWith: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/types/${encodeURIComponent(typeId)}`, { expected_revision: revision, replace_with: replaceWith });
export const leaveOutLines = (baseId: string, draftId: string, revision: number, lines: number[]) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/leave-out`, { lines, expected_revision: revision });
/** With `cardIds` only these cards; the others stay with their author. */
export const submitDraft = (baseId: string, draftId: string, revision: number, cardIds?: string[]) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/submit`, { expected_revision: revision, ...(cardIds ? { card_ids: cardIds } : {}) });
/** Throws away the version the person looked at, and never one written since. */
export const discardDraft = (baseId: string, draftId: string, revision: number) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/discard`, { expected_revision: revision });
export const returnDraft = (baseId: string, draftId: string, revision: number, comment: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/return`, { expected_revision: revision, comment });
export const removeDraftCards = (baseId: string, draftId: string, revision: number, cardIds: string[]) =>
  send<{ status: string }>("POST", `${ofDraft(baseId, draftId)}/remove-cards`, { expected_revision: revision, card_ids: cardIds });
/** Confirms the proposed kind, or gives its links the one named instead. */
export const decideProposedKind = (baseId: string, draftId: string, revision: number, kind: string, replaceWith: string) =>
  send<unknown>("POST", `${ofDraft(baseId, draftId)}/relation-kinds/${encodeURIComponent(kind)}`, { expected_revision: revision, replace_with: replaceWith });
/** With `cardIds` only these cards; the others stay in the draft. */
export const publishDraft = (baseId: string, draftId: string, revision: number, olderConfirmed = false, cardIds?: string[]) =>
  send<Publication>("POST", `${ofDraft(baseId, draftId)}/publish`, { expected_revision: revision, ...(olderConfirmed ? { older_confirmed: true } : {}), ...(cardIds ? { card_ids: cardIds } : {}) });
