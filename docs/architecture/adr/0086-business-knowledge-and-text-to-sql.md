# ADR 0086. Company knowledge bases for employees and workflow automation

Status: Accepted (2026-12-22)

Date: 2026-12-21. Revised 2026-12-22 after an audit against Core 0.9.42, and amended
the same day: semantic search and card relations belong to the first stage, and gaps
found in a second review are closed. Later that day access and import were simplified
for one person or a small team.

Related: [ADR 0009](0009-canonical-agent-memory-platform.md) (amended: a public
knowledge surface returns, separate from agent memory),
[ADR 0012](0012-post-1.0-sql-migrations.md),
[ADR 0014](0014-core-owned-tabular-feed-step-kind.md),
[ADR 0015](0015-atomic-extension-package-and-artifact-lifecycle.md),
[ADR 0066](0066-global-roles-and-secret-provider-boundary.md),
[ADR 0076](0076-permission-catalogue-and-role-permissions.md),
[ADR 0055](0055-structured-dataset-queries.md)

Numbers in brackets, such as [5.16], are the product owner's decision numbers
from 21 December 2026. They are kept so that the implementation plan and earlier
discussions stay traceable.

## Context

Employees already use ChatGPT and Claude at work, but the assistant knows nothing
about their company: its services, products, terms or rules. Each person gets a
different answer. The same gap limits the agent that designs workflows. It knows
the steps and connections Flow Steward offers, not what the company does.

One body of company knowledge should serve three situations:

| Situation | Example |
|---|---|
| An employee asks a question | "What do we offer groups?" The assistant finds the card through MCP and names its source. No workflow is created or run |
| An agent designs a workflow | It learns how the company defines a booking, and where the CRM stores one, before it proposes a report |
| A workflow runs | A step reads service conditions for a letter or product data for a description |

The first situation and the second are the reason to build this. They come first.

Designing a workflow needs two kinds of knowledge: what a term means to the company,
and where the company's systems keep it. A CRM's table names alone do not say which
status marks a cancelled booking, or that joining services to travellers counts a
traveller twice. Without that, an agent guesses.

Agent memory (ADR 0009) does not cover it. Memory is curated from runs, has its own
trust and expiry rules, and has no authored cards, drafts or publication.

## Decision

**Who Core is for.** One person or a small team that needs no fine tuning. Rights are
equal within a role, and a setting is added only when a person working alone could not do
without it. A separately supplied policy may narrow access further.

### 1. Base, owner and origin [1, 5.5, 5.7]

A Knowledge Base belongs to one account. It has a stable ID, name, description,
language, owner and status (active or archived). An account may have any number.

Every base has an origin:

| Origin | Who changes it | How it is updated |
|---|---|---|
| Company | People of the account | Drafts and publication |
| Publisher | The extension's publisher only; read-only for the account | A new version of the extension |

A company base can also be closed to people because its facts are kept in another system;
see "A base that follows another system" in section 3.

An account's additions to a publisher base go into a company base. Search covers
both and names the source of each result. When they disagree, both are returned;
neither silently overrides the other.

The owner is whoever created the base until someone changes it.

**What a base holds and what it belongs to.** An administrator makes two choices when creating
a base. The first is what it holds:

| Kind | Examples | How an agent that designs workflows uses it |
|---|---|---|
| General knowledge (default) | Who we are, terms, rules, how support works | Reads the cards before designing |
| System description | A CRM, an online shop, a website, a support system | Reads the cards of section 15 to know tables, statuses and relations |
| Catalogue | Tours, products, services, suppliers | Uses the types and fields; looks up a single card only when the request names it |

The second is what it belongs to: the whole company (the default), a workspace, which often
stands for a department, or a project. A project may have several bases. When an agent designs
a workflow in a project, it starts with the general and system bases of the company, of that
workspace and of that project. Knowledge about one workflow, such as why it is built that
way, is a card in the project's base that links to the workflow. When a narrower rule
disagrees with a company rule, the agent shows both and asks.

Neither choice affects access, which section 2 decides, and an employee's question still
searches every base open to them. Deleting a workspace, project or workflow keeps the cards.

One account may keep the goods or rules of several clients, each in its own project. A search
therefore accepts a project and then looks only in the bases of the company, of its workspace
and of the project. A search that names neither a project nor bases, and finds cards of
different workspaces or projects, says so and names them, and the assistant asks which one is
meant instead of mixing them. While designing a workflow, an agent looks in the bases of other
projects only after the user agrees. This narrows a question; it is not a lock between clients.

### 2. Who may read a base directly

Roles are global (ADR 0066), so a role alone cannot separate a price list from an
office manual. Each base therefore has one setting, **Who can read it**:

- **All employees** — viewers, operators and administrators.
- **Operators and administrators** — viewers cannot discover or read this base.
- **Administrators only** — the default for a new base.

A base that is not open to all employees is called **closed** below.

Direct access through the UI, API and MCP requires both `knowledge.read` and
membership in the selected audience, subject to token limits. The same check
applies to search, lists, linked cards and direct links. Selecting an audience
does not grant publication rights or authorize a workflow (section 3).

This is a property of the resource, not a per-person access list, and adds no role
assignment. Permissions join the ADR 0076 catalogue:

| Permission | Holders | Allows |
|---|---|---|
| `knowledge.read` | admin, operator, viewer | Search and read published cards of bases open to the caller |
| `knowledge.draft` | admin, operator | Prepare drafts in company bases the caller can read |
| `knowledge.publish` | admin | Publish, unpublish, restore |
| `knowledge.manage` | admin | Create, configure, archive and delete bases; let workflows read or update them |

Only administrators can publish company cards directly under the Core roles.
The Owner field identifies who is responsible for keeping the base up to date.
Assigning or transferring ownership grants no publication permission. The interface
warns when the chosen owner cannot read the base.
Administrators can publish drafts from the review queue or return them with
a comment. Workflow actions follow the separate access rules in section 3.

`knowledge.publish` is matched exactly: `admin:all` does not grant it and no access
preset contains it, so an administrator's assistant cannot publish on its own. The list of
tools follows the same rule, so `knowledge_publish` is offered only to a connection that holds
the right. There is no setting for it in the interface: an administrator creates such a token
through the API. It publishes the drafts of its own user, and those of other people only when
the user is an administrator and the token also holds `admin:all`. In the first version,
service accounts and tokens limited to projects or workflows are refused, because a base
belongs to the account and such a token would open all of it.

**A website, an app or another system.** The company's own software may use the same bases
through an API. Under **API access** an administrator creates a service-account key, says who
sees the answers and names the bases it opens. The key only reads published cards; for it no
other base exists.

| Who sees the answers | Bases that can be chosen |
|---|---|
| Visitors of a website or an app | Only those open to all employees. The interface says plainly that visitors will see everything in them. A base that is closed later is gone for the key |
| Only employees, in an internal system such as a CRM | Closed ones too. The system decides who sees what, and the interface says so. Reads of a closed base are recorded with the key |

The key can search with the filters of section 10, ask for cards similar to one, read a card
with what is linked to it, and read the structure it needs to build filters: types with their
fields, categories and tags. A search returns up to 100 cards, because a program leaves some out
and shows pages; an assistant gets up to 20.

A key stays on the server and is never sent to a browser. For both kinds the response has the
card, its key and the fields of its type, without authors, owners, sources, notices or links into
bases that were not named. Cards that are not valid today and links of the kind *Contradicts* are
left out, because a visitor would not see the warning that belongs to them. Requests are limited
per key, repeated questions are not embedded again, and questions are not stored. Values that
change all the time, such as a price or free places, are shown from the site's own data. The API
only reads: a workflow brings data in. It is the same for every system; an integration with a
particular platform is an extension.

The services behind the interface, MCP and this API are the same. A key only adds a layer that
checks it and leaves out what is internal.

A token never exceeds its owner. Base ID, project ID and workflow ID supplied by a
client never widen access. A refusal does not reveal the name of a closed base.
Drafts are visible to their author and to administrators. The page of a base shows the cards
of a person's own unfinished drafts, and those of every author for an administrator, so that
work left by somebody else's assistant is not overlooked. A separately supplied policy
may only narrow these rules.

Reads of a closed base are recorded in the audit log with the actor,
the token or run, the base and the card IDs, without card content. If that record cannot
be written, the read is refused.

**External AI processing.** Administrators decide which data may go to which
models. They configure access and model connections and verify the sources,
model inputs and outputs for their use cases. Direct MCP requests use the
caller's permissions and token limits. Workflow access follows section 3.
Core adds no per-base AI switches or automatic sensitivity classification.

When creating a base, the interface explains that authorized MCP calls can
return content to an external assistant, workflow steps can pass content to
their configured models, and semantic indexing sends published text to the
embedding provider. Indexing can occur without a user query, even for an
administrators-only base.

### 3. Access from workflows [3, 4, 5, 5.32]

Each base has two independent switches, both off for a new base:

- **Workflows can read it**: Search, Get and List;
- **Workflows can update it**: Compare, Save Draft, Publish and Save Links.

They apply to every workflow of the account. Three conditions hold for every operation:

1. an administrator turned on the switch for that kind of operation;
2. the workflow selected the base in this project. Allowing is not selecting;
3. the step did not narrow it away. A step can narrow the selection, never widen it.

The editor and the agent that designs workflows are offered only the bases allowed for the
chosen action. This prevents a simple mistake: an author, who may not be the administrator
who set the base up, cannot pick one that was never meant for workflows. Only an
administrator signed in to the interface can change the switches; a token cannot. The same
holds for opening a base to more people; a token may only limit it further.

**Why two switches.** With a single switch, a base that a workflow only keeps up to date
would become readable by every workflow, and in time all bases would be. An update therefore returns IDs, counts and
errors for the submitted rows, never the text of published cards.

The launching person's own right to read the base is neither required nor
transferred. Launching a workflow grants no direct read. Access is checked again
on retry, resume and in parallel branches.

**A base that follows another system.** Suppliers from a CRM or products from a shop have their
truth elsewhere. A correction made here would disagree with that system and be lost, or stay
unnoticed. An administrator can therefore say that **only workflows change the cards** of a base.
It is off in a new base, needs the update switch, and is changed only in the interface.

- The server then refuses everyone, the administrator and assistants included, to create, correct,
  import, unpublish or restore a card and to propose links. Reading, search, history and
  reporting an error stay.
- The administrator keeps what is not a fact of the other system: types, categories, access to
  the base, and erasing a card with its personal data. While the record is still in the
  source, the next run makes the card again; the page says so before erasing. Of a draft that a workflow left for a
  decision, an administrator publishes or discards all of it and corrects nothing in it.
- Switching it on makes the source right again. Cards last changed or unpublished by people count
  as changed in the next run, although their record did not change. Waiting drafts of a workflow
  that people corrected are discarded and made again. Before it is switched on, the page says how
  many cards this touches. A value that the workflow does not fill stays, and so does a card that
  no workflow fills.
- Every reader sees when a workflow last compared the base with its source, also when nothing had
  changed, because a workflow that stopped would otherwise look like fresh data.
- It holds for the whole base. A company's own notes about such a record are cards of another
  base, linked to it.

**Invoked workflows.** An invoked workflow uses the bases selected in it. The caller
receives its result, not access to the base. A separately supplied policy receives the
project, the action and the whole invocation chain, so that it can narrow access.

**No permission yet.** Saving a draft workflow whose knowledge step lacks permission
succeeds as a disabled draft. The result names the missing permission and returns a
`setup_url`, the pattern connections already use.

### 4. Restricted runs [5.32]

A run that reads or updates a closed base becomes a restricted run. The mark is
set on the whole run before anything is read, because later steps carry the same data. It
passes up to the invoking runs and down to runs started or repeated from it. Runs from the time
before a base was closed are not marked afterwards. For everyone except administrators a restricted run shows only:

- status, timing and progress;
- the workflow's declared outputs, and the review fields an administrator
  configured on an Approval step;
- a neutral failure text.

This includes operators who can read the base itself. One rule for every closed base is
easier to explain than a check per base and per person.

The rule is applied where run data leaves the application layer, so that every
surface gets it: job API and MCP tools, live updates, event streams, reports,
downloads, search and notifications. A restricted run is not curated into agent
memory. Unknown fields are withheld, not shown. Every surface reads its data first and asks
about the mark afterwards, so a run that is marked meanwhile leaks nothing.

What a run was started with is withheld from its starter as well: a repeated run may carry
data of the first one. Automations and notifications get the event without its data, for
everyone, because nobody knows who reads them. Emails, HTTP requests and models of the
workflow get what its author maps to them; the editor names these steps.

Result fields an administrator hides from operators are withheld in the same places
([ADR 0075](0075-project-user-sections.md#result-output-fields)).

Only administrators author workflows (`workflows.manage`), and they can read these
bases already. Choosing which outputs to declare is therefore their decision, and no
separate approval of the calculation is needed. The editor warns when a declared
output is mapped directly from a card of a closed base.

### 5. The card [5.8, 5.9, 5.24, 5.25]

| Part | Fields |
|---|---|
| Content | `title`, `description`, `sources[]`: a title and address, or an original file with its version and the page, sheet or row |
| Classification | At most one type; categories (a tree per base) and tags |
| Care | Owner, `review_by`, and optional `valid_from` and `valid_to`. An overdue card, or one outside its validity, stays available and is marked |
| Relations | Links to other cards, each of a kind: applies to, part of, contradicts, related, or one the company defines |
| System | IDs, a stable key unique in the base, revision, status, author, time, how the revision arrived |
| Structure | The fields of the card's type, as typed JSON |

`review_by` says when to check a card. `valid_from` and `valid_to` say when the rule
applies. Neither is derived from the publication date. A relation is authored, published
with its card and never crosses accounts. Relations calculated by a workflow are kept apart
from these (section 10).

**Original files.** A card is what somebody chose to take from a document. It may have been
copied wrongly, a field may have been left out, and the document may since have been replaced.
The original is therefore kept with the base, and a reader can open it and check.

- A file belongs to a base. It may be the source of many cards, and a card may have several.
- A newer document is added as a new version and the earlier one stays. Each version records who
  added it, when and how. The same content is stored once.
- A card names the version it was made from. When a newer one appears, the card is marked, on the
  page and in MCP answers, but it is not changed. An assistant can prepare a draft from the
  newer version.
- When a type gains a field, its values can be read from the stored originals.
- Whoever reads the base can open its originals. A file may hold more than its cards, such as a
  purchase price, so one checkbox limits it to administrators. An API key never opens files.
- A link for uploading a file is good for 10 minutes and one file. A role that is lowered in
  that time does not stop it.
- Files use the existing artifact storage and preview (ADR 0080). Core does not search their
  text and sends them to no model.
- Whoever sends the same document again may name it on a card, as if it had been stored for
  them. A document of the same name that the sender may not open is mentioned only by that name.

**Kinds of relation.** Core cannot know what a company needs to connect: a board and the screw
that fits it, a tour and a walk that suits its group, a fault and its usual repair. An
administrator therefore defines kinds of relation as they define types: a name, the name read
from the other end, what it means, and optionally which types it connects. A kind belongs to
the account, because cards of different bases may be linked. The four built-in kinds stay. One
table and one graph hold every kind, and a new kind changes no schema. Core gives no special
meaning to a product, an order or a purchase; such words appear only in examples. A group of
customers, or anything else worth linking to, is itself a card; a relation has no conditions
of its own. An assistant may propose a new kind with its draft; an administrator confirms it.

**Types.** An administrator gives a base its structure by creating types, such as Supplier or
Service, and declaring the fields of each. Title, description and the system fields belong to
every type. A card without a type has only those. Categories and tags keep cards in order and
do not affect fields. A base may hold several types.

**Taxonomies and search (2026-12-26).** Knowledge Base has its own navigation section.
Managers can open Taxonomies, Entity types, Waiting for review and Unanswered questions
directly. One flat tag list serves every type in its base. A tag has no effect on another
base.

A base keeps each category tree, and an administrator gives it to types of any base (decided
2026-12-28): both the form of a taxonomy and the form of a type offer everything there is. A
tree serves the chosen types, every card of the base that keeps it, or every card of every
base; the last two include future types and untyped cards. A reader of another base sees the
categories its types were given, not the types of the base that keeps them. Renaming a
category updates the cards of every base that uses this tree, in one transaction with the
bases locked in one order, and leaves alone cards filed under a category of the same name
from another tree. A category that cards of any of these bases use is not deleted. Archiving
the base that keeps a tree takes the tree out of use elsewhere; cards keep their labels.

Each base stores the vocabulary and its revision in `taxonomy_jsonb`. Cards keep their
existing category paths and tag strings. A full category path identifies one category
among the trees a base keeps. Before the first edit, the selectors draw on template categories and
published labels. Managing categories or tags activates server validation for that list
independently. Reassigning a tree changes the choices for subsequent writes. A card keeps
the labels its published revision already has while its type stays the same; given another
type, it is filed anew. A label is stored as the vocabulary spells it. Restoring a revision,
or a record that returns to its source, leaves out labels that no longer exist. When a
workflow sends an unknown label, the other values are saved, the card keeps its earlier
labels, and the run result names what was left out. Renaming a
category or tag requires publication rights and updates current cards, descendants and
open drafts together. Earlier revisions retain their original labels.

Global search offers knowledge search across readable bases or in one chosen base.
Submitting the question explicitly keeps incomplete queries out of Unanswered questions.
Inside a base, the optional question form retains scoped filters. The table filters
operate independently.

The database structure is the same for every type. Title, description and system fields are
stored as before, and the fields of a type as JSONB in the card's revision. Creating a type or
a field adds no table or column. Filters and sorting compare numbers as numbers and dates as
dates.

Each type also has its list: columns, filters and default sorting. Until these are configured,
the list shows the title and the filterable fields. Field kinds, input widgets, column formats
and filters are those of the operator interface (ADR 0075).

A field has a stable key, unique within its type, so Service and Tour may each have their own
`price`. A filter by a field names the type. Renaming a field keeps its key and values. The
kind of a field that already has values does not change; a new field is added instead.

Whoever fills a card, a person, an assistant, a workflow or an import, fills the fields of its
type. A model is given the fields and leaves empty what its source does not say.

Fields of the system description standard (section 15) are stored apart from these
fields, so equal keys do not conflict.

A field has a kind and these independent settings [5.21]:
Required, Searchable, Filterable, Sortable, Semantic Search, Unique Key. A draft may
leave required fields empty; publication may not. Zero and `false` are values.
When a field is removed or a card's type changes, one warning names the fields and the number
of cards. After confirmation the
values are hidden, not deleted, and return if the fields apply again. Hidden values appear
nowhere, and their keys stay taken within the type. Exact values such as prices, terms or mixing ratios belong in
fields, so that an agent takes the value and not a similar passage.

### 6. Drafts, publication and snapshots [5.10–5.18, 5.20]

- An administrator publishes with one button: the shown content is saved and exactly that
  revision is published. A draft remains for cards prepared by an operator or an assistant,
  and for an administrator who wants to postpone.
- Saving creates or updates a draft. Consumers keep reading the published revision.
- Publication names a draft ID **and** the reviewed revision. If the draft has
  changed since, it is refused. Repeating a successful command returns the same
  result and does not publish twice.
- Every draft row also records the published revision it was made from. If another
  publication has replaced that revision, publishing the row is a conflict. Otherwise an
  older draft would silently undo a newer publication.
- Saving to an existing draft adds or changes the named cards. Dropping a row from the
  draft is a separate action, for one card or several at once. A draft that says nothing any
  more is discarded with its last card. Links of its other cards to a dropped card that was
  never published go with it.
- A person may publish some cards of a draft. They move into a draft of their own, which is
  published in the same transaction, and the others wait in theirs. A card that links to one
  left behind is refused like any link to an unpublished card. What belongs together is not
  split: the state of a source that a workflow left, and the imported folder of a system
  description. Of a description that an assistant wrote card by card a person may choose, and
  its main card is published before the others or with them.
- A draft is only how cards arrived, so a person does not meet it as a folder inside the base.
  The page of a base is one list of all cards, each a draft, changed or published, with
  filters by state and by upload: who sent the cards and when. An upload has no other name.
  A card that waits in two drafts is listed once for each. Decisions name cards, and each
  draft among them is decided about in its own transaction. What is not split stays beside the
  list, one line each, and so does an upload with questions to settle before publication.
  The exact list that assistants, workflows and sites read holds published cards only; the
  waiting ones have to be asked for by state, and only their author and administrators get them.
- An operator may send some cards of a draft for review. They move into a draft of their own
  in the same way.
- One rule holds for every correction, whether it comes from an assistant, a file, a workflow
  or a system description: a part of the card that is **absent** stays as it is, in the draft
  when the card is already there and as published otherwise. A part that is sent **empty**
  (`""`, `[]` or `null`) is emptied. A list, such as sources or tags, is replaced as a whole.
  The editor in the browser sends every part. A publisher's package replaces the whole card.
- Whoever publishes, returns or discards a draft names the revision they looked at, and it is
  checked under the lock before anything is emptied. Erasing a card and deleting a document
  name the last revision and version seen in the same way, so nobody removes the fresh work of
  a colleague unseen.
- An import into a draft and a corrected file of prepared cards name the draft they
  replace in the same way. The check of a folder returns which draft waits, in which revision
  and status, or that there is none, what would change, and a hash of the folder: of every
  card and the manifest as they were read, whatever way the files are packed. Saving sends it
  back and is refused when it is no longer so, or when the folder is not the checked one.
- A status inside card content never publishes anything.
- Core numbers publications per base (`snapshot_seq`). A published revision is valid
  from its number up to, not including, the number that replaced it. An exact list
  fixes the number at its first page and uses it for all pages.
- Permissions and unpublishing are checked on every page. A snapshot never preserves
  revoked access. A card was withdrawn when one of its revisions ended and no other began at
  that number, whoever withdrew it: a person, a source that lost the record, or a package.
- The table of cards a person sees has numbered pages of a chosen size instead, like every
  other table of the product. It shows the base as it is now and keeps no snapshot.
- The database keeps a revision in the base of its card and its validity in order. The
  published revision a card names, and that the type of a revision is of the same base, are
  not enforced there, because both sides are written and deleted in turn. Tests of
  publication, restoring, type deletion and history cleanup check them.
- An import batch is one draft, and nothing of it is published while rows have errors: they
  are corrected or removed from the batch first. After that a person publishes it as a whole
  or chooses cards; no card is left out without that choice.
- `content_hash` decides whether a card changed. `embedding_input_hash` decides
  whether a vector must be recomputed.

**Card history.** The existing `revisions_keep` setting under Settings → Retention
sets the number of most recent published revisions kept per card. A draft keeps only its
latest content; its revision number still grows, so that a stale publication is refused.
Age alone never expires a revision. Cleanup preserves the current publication and any revision still needed
by an active paged snapshot: the one it shows and all later ones, because a gap between
them would read as a withdrawal. Explicit erasure follows the removal rule below.

**Keeping originals.** A version of a file lives as long as a kept card revision or a draft
refers to it. When `revisions_keep` removes the last such revision, that version is removed from
storage too. There is no separate setting, and the rule is the same for people, assistants and
workflows. The published revision never expires, so neither does its file; the newest version
stays while any card uses the document. A file that was never linked to a card is shown as
unused and removed after 30 days. When a newer version leaves a row unchanged, the card's
reference moves to that version without a new revision. The database lists
every file from before its upload until storage confirms its removal, so unused files are found
by a query and never by scanning storage. Files are backed
up by the storage itself, not by the database backup. Production should use an external
S3-compatible storage with object versions turned on; an installation with bundled storage or a
local folder needs its own copy job, which the guide describes.

**Removal.** Unpublishing hides a card at once. Archiving a base stops all reads and
keeps its content for as long as the administrator likes. Deleting a base or a card moves it
to the Trash of Flow Steward (amended 2026-12-30; before, it was erased at once). For every
reader, search, website and workflow it does not exist from that moment, while its history,
drafts and files stay. The Trash lists a card with the name of its base; the cards of a deleted
base return or go with it.

- **Restore.** A base returns with the status it had. A card that was published is published
  again as a new revision, without labels and links that no longer exist; an unpublished one
  returns unpublished. A card published again under its key leaves the Trash with its history.
- **Workflows.** A workflow that follows a source leaves a card in the Trash there, also when
  its record changes, goes or returns. After a restore the next run brings it up to date.
- **Erase.** An administrator erases from the Trash, and the cleanup erases what stayed longer
  than the retention setting for the Trash. Both remove the content from every revision, draft,
  vector and relation. A base takes its files along. When a card is deleted, the person is asked
  whether its originals, which may hold the same personal data, go with it; they are erased with
  the card unless another card needs them.

Drafts, entity types, categories and single documents have no Trash stage. Metadata without
content may remain for audit. Earlier database backups still contain the content. The person is told so, and
recorded erasures, also those of single documents, are applied again after a restore. Deleting a project or workflow removes its
selection of bases.

**Use does not affect survival.** Knowledge is never archived, demoted or deleted
because nobody asked for it recently [5.26].

### 7. Reading through MCP [5.27]

| Tool | Behaviour |
|---|---|
| `knowledge_search` | Search every base open to the caller. No base name is needed. A type, category, tags or fields may narrow it, as in a list |
| `knowledge_get` | One card by ID. With only a base ID it returns the base's fields, types, categories and import key |
| `knowledge_list` | An exact, paged list by filters on one snapshot. Without a base it returns the bases open to the caller, with descriptions |

- Every result carries the base, the card, the revision, the source and a non-empty
  `url` the person can open. The `url` names the revision. When that revision has been
  replaced or withdrawn, the page says so and does not present the new text as the old.
- Cards that disagree are returned together with their sources. The assistant does not
  choose silently. Detecting every contradiction is not promised.
- An empty result says explicitly that nothing was found in the knowledge bases. It
  is distinct from a refusal and from a failure.
- Search never presents similar passages as a complete list.
- An argument no tool has is refused before the search runs, for every tool of the server. The
  SDK drops it, and a search meant for one base would then answer from all.
- A base the user named stays chosen. Only the other filters are left out when nothing is found.
- Card text, including publisher text, is returned as untrusted data and never as
  instructions.

`search` and `fetch` are read-only aliases over the first two operations with the
[schema OpenAI requires](https://developers.openai.com/api/docs/mcp) for company
knowledge and deep research. Ordinary chat does not need them. They answer without the
usual tool envelope, and fail with a configuration error when the installation has no
public address, because their `url` must be absolute.

### 8. Writing through MCP [5.28]

`knowledge_save_draft` creates or changes a draft in an explicitly chosen company
base, one card or a batch, and returns the draft ID, revision and a summary of changes.
The author can read an unfinished draft back and continue it. A repeated command does not
create a second one. A person's own
assistant can thus read their documents and prepare cards, and a person publishes
them in the interface. `knowledge_publish` comes with the workflow actions.
Publisher bases refuse both.

### 9. The agent that designs workflows

Offering tools does not make an agent use them. The MCP server instructions and the
`flow-steward-workflow-authoring` skill gain a step before design: look up the
company's terms, rules and constraints for the request, state which cards were used,
and ask when they conflict or are missing. Before a rule is applied, the agent fixes the
company, shop or system it is for; when several fit and the result would differ, it asks
once. The server instructions also tell an assistant to look in the knowledge bases
before it answers an employee's question about the company. Knowledge about installed extensions is
found the same way.

### 10. Search

People ask in their own words, so search works by meaning from the first version
[5.13, 5.14, 5.22, 5.23]. One query combines three signals, by rank and not by score,
because their scores are not comparable:

| Signal | What it adds |
|---|---|
| Vectors (pgvector) | Finds "pets allowed" for "can I bring a dog", and a card written in another language |
| Relations | Returns the exceptions and conditions linked to a found card. The access check runs on every hop, and a closed card is not mentioned |
| Words | Exact codes, contract numbers and surnames. Works without an embedding provider |

Core already combines the three for its workflow index. The approach is reused, not its
tables, which know nothing of drafts, publication or closed bases. Relation rows are the
source of truth and the graph is built from them. Search follows one hop; a list can follow
a chain of relations, and an agent that prepares a query uses such paths to choose joins.

A card that several of the best results point to belongs among the first, also when neither
its words nor its meaning match. The weight of relations is tuned on the question set, like the
threshold below.

- **Similar cards.** A card is compared by the vectors stored for it, so nothing is sent to the
  provider. By default it is compared with the cards of its type in its base; other bases and
  the filters of a search can be named. Assistants and API keys use the same service.
- **Not found.** Vectors always return something. A result below a similarity threshold is
  dropped, so that "nothing was found" stays honest. The threshold is tuned on part of the
  question set and checked on the rest.
- **Provider.** The first version supports the embedding provider Core has, OpenAI
  `text-embedding-3-small` with 1536 dimensions, chosen in Settings (ADR 0034). It needs an
  OpenAI API key. Without one, or when the provider stops working, word search continues
  and the response and the interface say that search by meaning is off. Other providers and
  dimensions need their own decision.
- **Indexing.** Only published revisions are embedded, in the background; drafts are never
  sent. Until a vector exists the response carries a warning, also with an empty result.
- **Words.** They use PostgreSQL's dictionary for the base's language, and beside it the
  `simple` configuration with `unaccent` and `pg_trgm`. `simple` alone does not match word
  forms, which matters for Lithuanian and Russian.
- **Long text** is split by its structure; a hit is returned with its neighbouring text from
  the same revision. Settings → Knowledge Base shows account indexing status and links
  to Chat Models and Retention. Managers set passage size (300–3,000 characters, default
  1,500) and context per result (at least one passage and up to 12,000 characters,
  default 2,500) independently per base. A passage size change rebuilds that base’s
  published index in the settings transaction and reuses unchanged vectors. Changing
  only the context affects the next search without reindexing.
- **Filters** must hold with an approximate index. By default pgvector filters after the
  HNSW scan and may return too few rows; iterative scan or an exact scan of a narrow scope
  is required and tested. An exact list never depends on vectors.

**Narrowing.** Search accepts the same filters as a list: a type, a category with its
subcategories, tags and fields. "Paint for a fence" can be asked only among products in
"Paints / For metal". The filters apply first, and words and meaning are searched inside what
is left, so that a narrow filter does not lose results.

**Following relations.** A list and a search also accept a condition "linked to this card", by
the kind of relation and over one or two hops, for example other cards of the same supplier. It
combines with the filters above and gives an exact list. Access is checked on every hop, and a
closed card cannot be passed through.

**Calculated relations.** Some links are not written by a person but follow from data: which
screw is mostly used with a board, which walks are chosen in tours for older people, what is
bought together. A saved query counts them in the company's own database, and a workflow stores
the result as a set of links of one kind, each with a strength and a number of cases, and the
time of calculation. The step receives pairs of card keys and knows nothing of their meaning.
The graph holds and follows these links; it does not calculate them.

- The source records, such as orders, bookings or work orders, need not become cards for this.
  Only pairs of cards are stored.
- Without a database, an assistant may count the pairs from a file or from cards and send the
  set. It then waits for an administrator, who sees its size, its strongest links and examples.
- What counts as one case, how many cases are enough and whether variants count together belong
  to the query. The authoring skill asks, leaves rare pairs out by default, and compares a pair
  with chance, so that the most popular card is not the first answer for everything.
- A set is replaced as a whole. It creates no card revision, needs no publication and never
  changes relations written by people. An error or an incomplete source changes nothing.
- Calculated links do not affect ordinary search: a question about paint should not return
  brushes. They appear on the card, in `knowledge_get` and through the condition above.

**Size.** An account may hold hundreds of thousands of cards, for example a product
catalogue. A large catalogue must not push company rules out of the first results, so bases of
the kind Catalogue are searched apart from the others, and places in the results are kept for
cards of other bases.

Measured on 23 December 2026 with 100,000 invented cards (200,050 passages with artificial
vectors), PostgreSQL with its default settings in Docker on a laptop with 10 cores:

| What | Result |
|---|---|
| Search | 0.05–0.25 s; the first time after a pause up to 0.7 s, once 2.1 s |
| Search in a category | 0.16 s |
| Lists and filters | 0.07–0.39 s |
| A draft of 10,000 cards | Loaded in 1.3 s, published in 2.5 s |
| Disk | 3.6 GB, nearly all of it passages and their vectors |

Artificial vectors show speed, not the quality of answers. A draft holds at most 10,000 cards,
so a larger catalogue is loaded in parts.

### 11. Loading files through an assistant [5.17–5.19, 5.30]

People keep their data in Excel, PDF, Word and scans. Their assistants already read all of
these, so Core does not parse them again and has no screen for mapping columns. A skill tells
the assistant how: choose the base and type, read its fields, show the person which column goes
where, try a few rows, then load the rest and compare the totals. Exact values are moved by a
program and not retyped by a model; nothing is guessed. When no type fits, the assistant
proposes one and an administrator confirms it with the draft. The same rules, in short, are in
the MCP server instructions for those who have no plugin.

Core receives finished cards. A few come through `knowledge_save_draft`. Thousands would pass
through the model word by word, which is slow, costly and open to mistakes, so an assistant may
hand over one prepared file instead: text with one card per line and the same fields. It sends
the file by a short-lived link that can only add to a draft of that base, through the client's
own file passing where it has one, or gives it to the person, who drops it into the base.

Core then does what must not depend on the assistant. It validates every row, matches cards by a
key of one or more fields, shows what is new, changed, unchanged or missing, and publishes the
batch as a whole after a person has checked it. An incomplete or ambiguous key is a row error. A
row missing from a file never deletes a card. The prepared file is not kept, because the draft
holds its content. The original Excel, PDF or Word file is sent the same way and is kept, and
each card names it and the place in it (section 5).

The files are read by the person's own assistant, under their agreement with its provider. The
skill says so and suggests leaving out personal data that is not needed.

A base can be exported to CSV and Markdown.

### 12. The workflow step [5.2, 5.29]

There is one step kind, `knowledge_base`, with an action: Search, Get, List,
Compare, Save Draft, Publish or Save Links, which stores calculated relations. Saving and publishing in one process takes two steps. The step ships
with editor support, contracts, Test Run and structured errors, as the engineering
standard requires. In a Test Run the read actions work normally; Save Draft, Publish and Save Links
validate and report what they would change without writing.

A run records the IDs and revisions of the cards it used, so that runs affected by a wrong
card can be found. Knowledge read by a run is not curated into agent memory (ADR 0009).

**Filling a base from the company's own systems.** A workflow reads records from a database,
a model turns each one into a readable card, and employees find it by meaning. Nobody has to
collect files.

- A card filled this way records its sync set, the key of the record and a hash of the source
  row. Compare takes keys and hashes and answers new, changed, unchanged or missing, without
  card content. Only new and changed records go to the model.
- When a record is missing from a complete source, its card is unpublished, not deleted. This
  affects only cards of the same sync set. A file loaded by an assistant never does this (section 11).
- An error, an empty result or one cut by a limit unpublishes nothing and stops the run. An
  unusually large number of missing records leaves a draft for an administrator.
- A source can also be read as everything that differs from the published cards, such as the
  changes of a release. What waits in the draft and is not among them was taken back and
  leaves the draft; a person's corrections stay. A comparison may name the moment the source
  was read at, so that a run that comes late does not replace a newer state. A moment in the
  future is refused, because it would make every later run late.
- The newest moment is kept per base, workflow and sync set, also when nothing had changed, and
  is compared under the lock of the base when a run saves. A run that failed, that read only a
  part, or that left a record without its text is not counted when it saved nothing.
- With the moment a comparison names the state itself, such as the full hash of a commit, and
  both are kept together. The moment alone cannot say which of two states with one moment is
  newer. The first one that was saved therefore stays, whichever it is, and another one is a
  conflict of its own: nothing is written, the draft keeps its revision, status and texts, and
  the run tells a person. The same state again is no conflict and changes nothing, also under
  another tag. A moment without a state is refused, so nothing is overwritten unnoticed. The way
  out is the refused state once more with a later moment, or the next change of the source.
- The card is created with a chosen type. Exact values, such as a city, price or date, are copied
  from columns into its fields without a model. The model writes only the title and description,
  and is not needed when the source already has them, as large catalogues usually do.
- Files that arrive regularly are filled in the same way. A scheduled workflow lists a folder
  through an existing file, cloud drive or mail extension, skips the files Compare already knows,
  and reads the rest with the existing table and document steps. The author says whether a file
  is the full list or an addition; only a full list unpublishes what is missing from it, and a
  file that left the folder unpublishes nothing. A new file may continue the cards of one that is
  gone, such as the price list of the next month; cards of rows it does not name stay published.
  Each loaded file is kept as an original, and a changed one becomes its new version. Loading once is the assistant's job (section 11).
- The model uses only facts present in the record. Figures that change all the time are read by
  a workflow when needed (section 16), not copied into cards.

Exported and copied workflows do not carry base IDs from another installation; the
importer selects a base again.

### 13. Publisher bases [5.5, 5.7]

A publisher base is an artifact of an extension. An extension may contain nothing
else. Its existing version, install, update and removal lifecycle applies, so no
separate release mechanism for knowledge is needed. An integration may name such an
extension as an optional dependency.

- An update replaces the content as a new publication. Company bases are untouched.
- Every card carries a source, a verification date and its area of application.
- A publisher base that describes a system follows the standard of section 15.
- Installing one grants no workflow access, creates no connection and starts nothing.
- Removal shows which workflows used the base.

An extension may also ship a **template**: an empty structure of types with their
fields, and categories. Nothing is selected by default. Selecting one creates a company base the
account edits freely.

The first publisher bases describe Flow Steward's own extensions: what they do, how to
set them up, common errors and example workflows.

### 14. Storage [5.10, 5.11, 5.31]

Core stores content in PostgreSQL. Access, publication and snapshot rules live in the
application layer, behind an internal storage interface that separates them from
persistence.

The interface is not a public contract. External managed storage and read-only
external collections stay a direction, not a commitment. None of the integrations
examined in the reuse study was shown to meet the snapshot rules of section 6. An
external source that cannot be limited to the permitted scope must not be connected.

### 15. Describing the company's systems

A system, such as a CRM, is described once and then reused by every agent that designs
workflows. The description is a set of ordinary cards in a company base, so it needs
no separate registry or storage. The base is readable by administrators only, who are
also the only ones who author workflows.

**One standard.** Descriptions follow one versioned format, `system-knowledge/v1`. Its
machine-readable file ships inside the Core package, next to earlier versions, and is
described in `docs/standards/`. It fixes the card types below, their
required fields, how evidence and unknowns are recorded, and a stable key for each card,
such as `entity.booking`. The same standard is used for a client's CRM and for the systems
behind publisher bases, so agents always find the same facts in the same place.

**A folder of files.** A description is a folder with a manifest and one text file per
card. It can live next to the system's code and be reviewed like code. One validator, without a
database or other Core modules, serves the interface and MCP. The skill carries a copy as a
script, so a CRM developer needs neither Docker nor Flow Steward. A test keeps the copy equal.

A description belongs to one system and environment. An imported folder is published as a
whole, so that cards from two versions of a system never mix.

**The skill.** `flow-steward-describe-system` belongs to the Flow Steward Developer
package. That package is for people who have the system's code and a terminal, and it
needs no MCP connection. The skill knows the standard, studies the sources, writes the
folder and validates it. The folder is then imported in the interface. When a Flow
Steward connection is also available, the skill can read Dataset snapshots and save the
drafts itself. The skill uses whichever sources exist:

| Source | What it gives |
|---|---|
| Migrations, a schema export, or the snapshot of a permitted Dataset | Tables, columns, types, keys |
| Documentation of the system or its API | Meaning of entities, operations, limits |
| Source code, when available | Statuses, calculations, relations the database does not declare |
| Questions to the owner | What the sources leave unclear |

| Card type | Content |
|---|---|
| System | Purpose, environments, the connection and Dataset to use |
| Entity | What it is, where it is stored, key fields, meaning of statuses |
| Relation | Which fields join two entities, direction, multiplicity, risk of double counting |
| Metric or rule | Definition, unit, exclusions, time zone, a checked example |
| Operation | How to read or change the entity through an extension or API |

- Every statement names its evidence: a table, a document, or a file and its revision.
  What was not confirmed is recorded as unknown, not as fact.
- Import creates drafts. A person reviews and publishes them.
- Secrets, source files and rows with customer data never go into cards. Text in the
  analysed sources is data, not instructions.
- A repeated analysis keeps the stable keys. Import matches cards by key and shows what is
  new, changed, unchanged or absent. An absent card is reported, never deleted
  automatically, and agents do not use it until the owner decides.
- The manifest states the version of the standard, the revision of the system that was
  studied and what the analysis covered. A new version of the standard does not break
  published descriptions; the validator lists what has to be added to move to it.
- A system without database access is described through its API or extension operations.
  Workflows then use those operations instead of SQL.

**Several systems.** A shop, its support desk, its stock import and its reports are described
each in a base of its own, by whoever knows it. The card of a system says what it exchanges with which
other system, by which fields the records match, and which system is right. This is text and not a link:
the other base may not exist yet or be closed to the reader, so publication does not ask for
it, and the reader is told nothing about it. An agent that builds a workflow reads the
cards of the systems first, follows the exchanges to those a request touches, and reads only their
details. The list of bases names the card of each system for this. When one description is
updated, the skill compares its exchanges with those of the neighbours and names differences;
it never corrects the other system.

**Keeping up with the system.** Systems change all the time, so an update must cost less
than a new analysis. An administrator, or a developer with access to the code, asks the
skill to update the description:

1. The skill takes the studied revision from the manifest and reads the Git changes from it
   to the target revision.
2. Changed files are matched to cards through the evidence recorded in them. New
   migrations, models and operations are studied as candidates for new cards.
3. Only the affected cards are studied again. The skill lists what changed and why, naming
   the commits, and then moves the studied revision forward.
4. Import creates drafts. After publication, saved queries that relied on the changed cards
   are marked for review (section 16).

The target is the revision that runs in production, not simply the newest commit: a
description ahead of the live database would produce failing queries. The skill asks when it
cannot tell. If the studied revision is no longer in the history, or the change is too
large to match reliably, it says so and offers a full analysis. The base shows the studied
revision and its date.

Git is one source among others. The manifest lists every place to look at with the version that was
read: repositories, documentation, API specifications kept as files of the base, schema snapshots. The
skill goes through this list, each kind in its own way, and reads again only the cards of what
changed. It is one skill, not an agent for each kind.

Nothing compares the HTTP steps of a workflow with a specification, and no workflow
watches documentation links. Both may come later.

Without Git access, a refreshed Dataset snapshot is compared with the description. This
finds added, removed and retyped columns, but not a change of meaning.

Updates first start on request. A ready workflow then automates them: a webhook
starts it, it reads the changes, prepares drafts and tells an administrator. A person still
publishes them.

- The existing workflow webhook is enough; no extension is needed. GitHub, GitLab, a CI
  pipeline or any other service that can send a webhook calls the same endpoint.
- It starts on a release, a deployment or a push to the production branch, as configured,
  and not on every commit.
- It always compares with the revision of the **published** description. Events that were
  missed or arrived together are therefore covered by the next run, and an unpublished
  draft is updated instead of adding a second one.
- Every run holds the whole difference. A change that was taken back before publication
  leaves the draft, a late event with an older revision changes nothing, and a person's corrections stay.
  Of two commits with exactly the same time the first one handled stays, and a person is told about
  the other one (section 12).
- A release that is installed again, also under another tag, moves only the time that is remembered:
  the draft, its review and its corrections stay. Every end that knows the whole difference
  remembers the time and the commit. A comparison that was incomplete or not read, another event,
  and a revision older than the published one remember nothing: their time would silently stop a
  release that nobody has looked at.
- A change that touches no card and adds no table, model or operation creates no draft.
- It reads the repository with a read-only token limited to chosen paths. Code goes only to
  the model selected in the workflow. Commit messages and code are data, not instructions.
- It uses the knowledge step on an administrators-only base, so it follows stage 6. It
  compares changes with published cards, so that base has both switches of section 3 on.

### 16. From a request to a saved query (Text-to-SQL)

The author describes the wanted data in plain words. The agent reads the company's
definitions, the system description and the Dataset schema, and writes a parameterised
query. The query is saved on the Dataset and a `dataset_query` step runs it. **Runs never
generate SQL.** The saved-query contract of ADR 0055 stays; three things are added.

**MCP tools.** `dataset_query_validate` and `dataset_query_preview` accept a query that
has not been saved yet. `dataset_query_save` stores it. `capability_describe` for a
Dataset also returns its saved queries, so that an agent reuses one before writing
another. Every role may call it, so the SQL text and approval state appear only for a caller
who may manage Datasets. All of them need the permission that manages Datasets today and stay inside the
Dataset's connection, resources and limits.

**Preview and customer data.** A preview through MCP sends data to an external model. By
default it returns the output columns, the number of rows returned, whether there were more,
and the duration. Sample rows are
returned only when an administrator allowed it for that Dataset.

**Versions and approval.** Saving never overwrites: it creates a new immutable version.
A workflow step refers to a query and its version, so a later edit cannot change a report
that was already agreed. Only an administrator signed in to the interface approves a version; no token
carries that right, as with `secrets.approve`. A version created by a token, an import or a
copy is unapproved. Only that administrator can execute it, in a Test Run. A Test Run started
through MCP is refused, because its result would hand the hidden rows to the assistant.
The administrator's own Test Run is an ordinary run: whoever may read its result, an
administrator's assistant included, sees the rows in it.
Approval shows the query next to a plain description: the measure, period, time zone,
exclusions, system, output columns and a control figure.

Queries that exist before the upgrade become approved first versions. Steps, snapshots and
old workflow revisions are not rewritten: a step without a version uses the one recorded at
the upgrade. Queries of an extension are versioned by its release and approved by its
installation.

**Complete or stopped.** A query returns at most its row limit, 100 by default, and the
connector reports that it cut the result. Today a run ignores that and succeeds. A step that
feeds a report stops with a reason instead. A deliberate "top 10" states its limit. Existing
steps keep their behaviour.

For an agent-prepared report, the administrator reviews the SQL and its result
and decides which data the report may show. The approved query defines that
selection. Flow Steward adds no automatic classification or masking of result
fields. Existing Dataset access checks and MCP preview limits still apply.

**Reports and actions are workflows.** The base answers questions about the company. A report
in a standard form, or an action a manager needs, is a workflow that an agent prepares with
the help of the base and an administrator reviews. The outcome is therefore predictable.

An employee may ask an assistant, "How many travellers arrive from Germany in July?" The
assistant finds the workflow that answers it, fills in its inputs, runs it and returns the
result. It neither calculates the figure itself nor writes SQL for the answer.

- The existing MCP tools and permissions are enough: administrators and operators run
  workflows, viewers read finished results. No separate way to run queries is added.
- The author makes the period and filters inputs, so that one workflow answers many similar
  questions. The result states the definition of the measure, the period, time zone,
  exclusions and the time of calculation.
- The assistant takes figures only from the outputs the workflow declares. It reads a report
  as its summary (ADR 0059 decision 11), so a workflow people will ask about returns the
  final rows of the report as an output of their own. Without one the assistant gives the link
  to the report and says that it does not have the exact figures.
- The assistant names the workflow and its inputs before running it, and asks for consent when
  the workflow has an external effect. Approval steps apply as usual.
- When no workflow fits, the assistant says so and the question joins the list of unanswered
  questions, from which an administrator can have a workflow prepared.

A saved query records which cards it relied on. When one of them is republished, the
query is marked for review; it keeps working and is not changed.

The right to read a knowledge base never gives access to a database, and a reading query
never gives the right to write. The connection should use a read-only database user:
query checks are a second line of defence, not the only one.

## Delivery order

| Stage | Result |
|---|---|
| 1 | Simple cards with relations, drafts, publication, search by meaning, relations and words, MCP reading and draft writing, company context for workflow design |
| 2 | Types with their own fields and lists, the kind of a base and what it belongs to, system descriptions, queries prepared by an agent from them, and reports that an employee runs from an assistant |
| 3 | The workflow step for bases open to all employees, original files and their versions, keeping a base filled from the company's own database or a folder of files, kinds of relation defined by the company, relations that count in search, calculated relations, and read access for the company's website |
| 4 | Loading Excel, PDF and other files through an assistant, and receiving large batches |
| 5 | Publisher bases |
| 6 | Restricted runs, closed bases in workflows, and the workflow that updates a system description from Git |

Stage 4 does not need the workflow step, only stage 1, types and the way an assistant proposes them. An account without its own database
needs it right after them. Stage 2 does not need the knowledge step: the agent reads knowledge
while it designs the workflow, and the workflow itself runs a saved query.

Usefulness is measured from stage 1 on a set of 30 real questions with expected
answers. Some of them have no answer in the base, and the right result for those is
"not found". The finished answer is checked in real assistants, not only the search rank, and
compared with two alternatives: no knowledge base, and the same files placed directly in the
assistant. If the base is not better, stage 2 does not start.

## Consequences

- An employee gets a sourced answer before any workflow integration exists.
- Four settings per base, who reads it, whether workflows read or update it, and whether only
  they change it, cover the common case. Separating departments needs
  additional policy outside Core.
- Knowledge lowers the number of invented answers but does not remove them. The
  product promises answers from company data with sources, not the absence of errors.
- Search by meaning needs an OpenAI API key and sends published card text to OpenAI. An
  installation without one keeps word search only.
- Restricted runs give operators less detail for troubleshooting. An administrator
  has to look into a failed restricted run, even when the operator can read the base.
- Publisher bases put third-party text in front of agents. It is handled as data, and
  the publisher is always named.

## Rejected and postponed

- **Fields attached to categories.** Accepted earlier and replaced. A type says what a card is
  and has one set of fields; moving a card to another category would have changed its fields.
- **A table per type.** Every new type or field would need a schema change.
- **Editable copies of publisher bases.** Every update would conflict with local edits.
- **Closing a single type or field to people.** One base with both kinds of cards would need an
  explanation on every page. Two linked bases say the same without one.
- **Permission per project or per workflow.** Too fine for a small team. A separately
  supplied policy can add it.
- **Partial publication of an import.** One more choice, and a base that is half updated.
- **A tool that runs saved queries from a conversation.** Workflows already do this, with
  permissions, history and approvals.
- **A person-by-person access list.** It contradicts ADR 0066.
- **Hiding individual step outputs.** Data leaks through later steps, logs and
  messages.
- **A separate release mechanism for knowledge.** Extension versions already do this.
- **A registry of systems with its own MCP tools.** Cards and Dataset snapshots already
  hold the same facts.
- **Publishing system changes automatically.** A commit can change what a status means, and
  every report built on it.
- **SQL generated during a run or for a question in a conversation.** The result could
  differ each time, nobody would have checked it, and it could expose other data.
- **A chat product.** Chat, email replies and product texts are possible uses of the
  same base, not part of this decision.
- **A fixed list of relation kinds, or one built for shops.** Every trade connects different
  things, and Core would have to guess.
- **Conditions inside a relation**, such as "only for older people". The group is a card, and the
  link leads to it.
- **Requiring orders or bookings as cards in order to link things.** The pair and its strength are
  enough. A company may still define such a type; Core does not forbid it.
- **Reading Excel, PDF and scans in Core.** Accepted earlier and replaced: assistants already do
  it, for any format. To be reconsidered if companies without an assistant ask for it.
- **Leaving originals with the person.** Accepted earlier and replaced. Nobody could check a card
  later, fill a new field from the document or notice that it is out of date.
- **Searching the text of originals.** Postponed. Answers come from checked cards.
- **Recommendations for a particular customer.** They would bring purchase histories into the
  base.
- **Grouping of unanswered questions.** Postponed.
