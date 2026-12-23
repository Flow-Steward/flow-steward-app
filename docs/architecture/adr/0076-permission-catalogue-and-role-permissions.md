# ADR 0076 Permission catalogue and role permissions in the database

Status: Proposed

Date: 2026-11-19

Related: [ADR 0066](0066-global-roles-and-secret-provider-boundary.md) (changes
one item), [ADR 0075](0075-project-user-sections.md),
[ADR 0057](0057-secret-catalog.md), [ADR 0047](0047-inbound-mcp-oauth.md) (agent access presets),
[ADR 0020](0020-oss-single-tenant-registry-boundary.md),
[ADR 0012](0012-post-1.0-sql-migrations.md)

## Context

The roles `admin`, `operator` and `viewer` are global (ADR 0066). Who has which
role is stored in the database: `roles` and `user_roles`. What a role can do is
described in code, in three places:

| Where | What it describes |
|---|---|
| `core/application/auth/operator_work.py`, `auth/config.py`, `auth_http_runtime.py` | Which writes operator may make; which routes are admin-only; by default a person's write requires admin |
| `assets/frontend/src/lib/auth/capabilities.ts` (`CAPABILITY_ROLES`) | What the interface shows to each role |
| `_required_http_scopes`, `core/entrypoints/mcp/server_tool_scopes.py`, `agent_access_presets.py` | Which scopes a token needs for a route and an MCP tool; AI agent access presets |

The three descriptions diverge. The ADR 0075 review found such cases: the
"Users & access" menu item shown to operator although the route is admin-only;
an agent preset choice that operator does not understand and may get wrong. The
rule "a role has the same permissions in the UI, API and MCP" now rests on
discipline, not on how the system is built.

The product needs:

- the same role permissions in every interface, checked by a test;
- a simple AI agent connection for operator and viewer: one button, the
  permissions of their own role, no choice of preset or lifetime;
- groundwork for a private edition: additional roles (for example, a workspace
  administrator), role assignment at workspace or project level, a permission
  editor. The open-source version will not have this until the community asks
  for it, but the core must not need rework when it arrives.

ADR 0066 forbids adding "unused policy registries, membership tables, switches
and user-facing controls in anticipation". This ADR changes that item for two
things: the "role → permissions" link and an optional scope for a role
assignment. Both are used right away: the first by every permission check, the
second by the check that assignments in open source are global.

## Decision

### 1. Permission catalogue in code

The module `core/application/auth/permissions.py` is the only list of
permissions. A permission is a key of the form `<area>.<action>` with a
description and flags:

- keys match the existing token scope taxonomy (`jobs.read`, `jobs.write`,
  `projects.read`, `workflows.read`, `registry.read`, `secrets:bind` and so
  on); missing ones are added to the same taxonomy: for example,
  `workflows.run`, `approvals.decide`, `secrets.value.write`, `users.manage`,
  `settings.manage`;
- the "exact match only" flag is kept for permissions such as `secrets:bind`
  and `secrets:write` (ADR 0057): neither `admin:all` nor the `*` pattern
  grants them;
- permissions stay in code because each one is tied to a specific check. A
  permission without a check is meaningless; a check without a permission is an
  error, and a test catches it (section 6).

### 2. Role permissions in the database

New table `role_permissions(role_id, permission_key)`. The `roles` table gets
`is_system boolean` and `description`.

- **System roles** `admin`, `operator`, `viewer` are filled by a migration and
  reproduce today's matrix with no change in behaviour. In open source their
  permissions cannot be changed through the UI or the API: this protects admin
  from accidentally locking themselves out.
- **Admin** gets every permission in the catalogue implicitly, not as a list. A
  new permission is available to admin at once, without a migration.
- **Operator and viewer** get an explicit list. By default a new permission
  belongs only to admin; to give it to operator, a migration must record that
  explicitly. The safe default is "denied".
- A key in the table that is not in the catalogue is ignored and logged; it
  does not affect permissions.
- The schema changes in `db/schema` and in a separate idempotent migration in
  `db/migrations`, with `baseline_schema_fingerprint` updated (ADR 0012,
  2026-11-01 amendment).

### 3. One effective-permissions function

`effective_permissions(principal)` computes the permission set once per request
and puts it in `ScopeContext`:

| Who | Effective permissions |
|---|---|
| A person in the browser | The permissions of their roles from `role_permissions` |
| A person's personal token (API, MCP, OAuth client) | The owner's role permissions ∩ the token's scopes. A token is never wider than its owner |
| Service account | As now: its grants and scopes (ADR 0066, item 4) |
| An extension at runtime | As now: its runtime grants |

Permissions say **what** may be done ("decide approvals"). Resource checks —
account, workspace, project, workflow, ownership, the token restrictions
`allowed_project_ids` / `allowed_workflow_ids` — say **on what**. They do not
change and are not replaced by permissions.

### 4. Every interface takes permissions from one place

- **HTTP.** A "route → permission" table replaces the `operator_work.py` list,
  the list of admin-only routes and the "a write defaults to admin" rule. A
  write with no permission in the table is rejected: closed by default.
- **MCP.** `server_tool_scopes.py` refers to the same keys. A tool still
  proxies the call to the API with the caller's token, so there is one final
  check. Discovery follows the role too (2026-11-27): after the token-scope
  filter, `tools/list` drops every tool whose permission the caller's role does
  not hold in the account the token is bound to (ADR 0085). The MCP server reads
  those keys from `/api/auth/introspect` with the caller's own token, which now
  returns `permissions` for a person and a person's token. Service accounts use
  token scopes. For tools that require a project or a linked workflow,
  `tools/list` also requests an account-qualified target permission summary
  using the same authenticated app introspection boundary. The summary carries
  permission keys and distinguishes non-deleted workflow links from enabled
  links used for workflow launch. Account and registry inventory keep their
  existing behavior. When the app lacks the projection or forwarding secret,
  MCP omits the affected methods from discovery and logs the degraded mode.
  Every actual tool call still goes through independent app authorization.
- **Interface.** Bootstrap returns the current user's `permissions`.
  `CAPABILITY_ROLES` is removed; the visibility of menu items, buttons and tabs
  is computed from permissions.

### 5. AI agent connection without choices

- Operator and viewer connect an agent with one button. The token gets the
  permissions of their role: the "same as me" preset. The server sets the
  lifetime, and the person gets a reminder before it expires. They have no
  choice of preset, permissions or lifetime.
- After connecting, they see the address, a "Copy" button and one short
  instruction for their client.
- Admin keeps the advanced settings (full authoring access, lifetime,
  restriction by projects and workflows), collapsed by default.

### 6. Test matrix

One test walks every HTTP route from OpenAPI and every MCP tool and checks
that:

- every write route and every tool has a permission in the table;
- for each system role, the interface, HTTP and MCP give the same "allowed /
  denied" answer;
- until `operator_work.py` is removed, the matrix from the database matches its
  list (a transition with no change in behaviour).

### 7. One system role per user

System roles are a ladder: viewer < operator < admin (`_ROLE_LEVELS` in
`core/application/auth/principal.py`). Checks take the highest role, so an
admin with operator and viewer also ticked has the same permissions as a plain
admin. The checkboxes in the user form hide this and make people guess.

- The user form offers a choice of one role out of three, with a short
  description of each role's permissions, instead of checkboxes.
- CLI `--role` accepts one value.
- The server stores one system role per user; if several arrive, the highest
  is kept.
- The migration leaves users with several system roles the highest one.
  Permissions do not change: the highest role is already the one in effect.
- `user_roles` stays a list of assignments. Several assignments are needed for
  different scopes (item 8) and for roles outside the ladder in the private
  edition, not for several system roles in one scope.

### 8. Role assignment scope (schema now, enabling it — private edition)

A role assignment can apply to the whole installation or to a part of it.
`user_roles` gets optional `workspace_id`, `project_id`, `workflow_id`. The more
fields are filled, the narrower the scope:

| Assignment | What it grants |
|---|---|
| No scope | The role across the whole installation (as everyone has now) |
| `workspace_id` | The role in every project of the workspace |
| `project_id` | The role in one project, in all its workflows |
| `project_id` + `workflow_id` | The role in one workflow of one project — exactly an ADR 0075 section |

Examples:

- operator only in project 1 — one assignment `(operator, project 1)`;
- operator in projects 1 and 2 — two assignments;
- operator in all projects — one assignment with no scope;
- operator in project 1 only for workflows X and Y — two assignments
  `(operator, project 1, X)` and `(operator, project 1, Y)`;
- different roles in different places: `(operator, project 1)` and
  `(viewer, project 2)`.

The item 7 rule applies to each scope separately: in one scope a user has one
system role. If the global role and the role in a scope differ, the higher one
applies.

Checks are not rewritten. Narrowing by projects and workflows already works for
tokens through `allowed_project_ids` / `allowed_workflow_ids` in
`ScopeContext`: lists, section menus, jobs, `require_project_access`,
`require_workflow_access`. User assignments fill the same fields. The one new
thing: when roles in different scopes differ, effective permissions are
computed for the request's resource (project, workflow), not as one set per
request; `effective_permissions` takes the resource.

In open source the service rejects a scoped assignment, and only the "no scope"
option applies — the single team trust zone of ADR 0066. The private edition
enables scopes, roles such as "workspace administrator", an assignment editor
and change auditing on top of these tables, without changing the catalogue,
the checks or the interfaces. If the community asks for project restrictions in
open source too, that is one decision — lift the ban — with no core rework.

#### 8a. Narrowing project scope (2026-11-26)

This amends item 8 for project-scoped assignments written through the scoped
roles port that Core offers to platform modules (ADR 0082 §3a). For these
assignments "the higher one applies" is replaced by narrowing:

- The global role is the ceiling. A scoped assignment never grants more than it.
- A person is limited when `scoped_role_users` holds a row for them. A limited
  person reaches only the projects they hold a project-scoped assignment for; in
  each of them the effective role is the lower of the global role and the scoped
  role. A person without that row is not limited, and their global role applies in
  every project as before.
- Only `operator` and `viewer` can be held for a project, and a person whose
  global role is `admin` cannot be limited.
- The limit row is separate from the assignments, so deleting a project — even
  the last one a person holds — never turns a limited person into an unrestricted
  one.
- A stored limit keeps applying when the feature that writes limits is no longer
  entitled (ADR 0082 §4). Only writes stop; the check and the interface still read
  the limit.
- The check fails closed: when the limit cannot be read, the request is answered
  with 503, as when role permissions cannot be read.

The middleware fills `allowed_project_ids` and per-project permissions
(`ScopeContext.project_permissions`) from the limit; a personal token acts within
the intersection of its own project list and its owner's limit. The app
bootstrap sends `auth.user.project_permissions` (a map of project id to sorted
permission keys, or `null` without a limit) so the interface disables actions per
project; it is sent whether or not the feature is entitled. Workspace- and
workflow-scoped grants are added by 8b.

#### 8b. Workspaces, projects and workflows (2026-11-26)

A company's departments (accounting, marketing, sales, IT, business lines) are
workspaces. 8a extends to three levels; its other rules (global role as ceiling,
durable limit row, `operator` / `viewer` only, admins never limited, fail closed,
limits kept after the entitlement ends) stand.

- A grant names one place: a workspace (`workspace_id`), a project (`project_id`)
  or a workflow of a project (`project_id` + `workflow_id`). The port takes
  `{scope: "workspace" | "project" | "workflow", id, role}`; a workflow grant also
  names its project, and the workflow must be a workflow of the account linked to
  that project. Every place must belong to the caller's account.
- A workspace grant covers every live project of the workspace and all their
  workflows. The projects are read on every request, so a project created later is
  covered.
- A workflow grant makes its project reachable, but in that project only the
  granted workflows (and their runs, approvals and search results) are reachable,
  unless a project or workspace grant also covers the project. The project itself
  holds read access (the viewer role, capped by the global role); acting on a
  workflow is checked against the workflow's grant.
- The effective role in a place is the most specific grant covering it — workflow,
  then project, then workspace — capped by the global role. A more specific grant
  may narrow as well as widen within the ceiling (a project viewer grant in an
  operator workspace makes the person a viewer there).
- A workspace without a covering grant, and every project in it, is invisible:
  lists, search, the dashboard and navigation. A workspace holding a reachable
  project is visible with read access.
- A limit applies only in the account it was set in (`scoped_role_users.account_id`):
  the person's grants are read only for places of that account.

The middleware fills `allowed_workspace_ids`, `allowed_project_ids` and, on the
scope, `project_permissions`, `workspace_permissions`, `workflow_permissions`
(granted workflows) and `project_workflow_ids` (projects reached only through
workflow grants). Guards: `require_workspace_access`, `require_project_permission`
(inheriting from the workspace; with an optional workflow) and
`require_workflow_permission`. The run query predicate, the dashboard, search, a
project's workflow list and the operator sections apply the workflow-only rule.
The bootstrap sends `workspace_permissions`, `workflow_permissions` and
`project_workflow_ids` beside `project_permissions`, each `null` without a limit.
Migration `20261205000800_multilevel_scoped_roles.sql` indexes the workspace and
workflow foreign keys of `user_roles`. A workflow grant uses the account-qualified
workflow identity of ADR 0020 step C4b: the trigger fills `workflow_account_id`
from the project, every read joins `registry_workflows` on
(`workflow_account_id`, `workflow_id`), and the workflow index has the same two
columns, so another account's workflow with the same id never names, keeps or
removes a grant.

Project-level listings in a project reached only through workflow grants
(2026-11-27). Each listing is decided by what its items belong to:

- An item that belongs to a workflow (runs, the queue, schedules, notification
  routes and deliveries, entrypoints, workflow secret approvals, project reports)
  is kept only when its workflow is granted. Acting on it is checked in its own
  workflow: changing, pausing, deleting and "run now" of a schedule load the
  schedule and check the permission in the schedule's workflow
  (`require_workflow_permission`: workflow, then project, then workspace), and a
  schedule of a workflow out of reach is answered as not found.
- Project-wide configuration that any workflow may use (connections, their secret
  approval status, the provider inventory built from connections, and extension
  project state) is shown read-only, and only the part a granted workflow needs:
  a connection one of its steps is bound to, a connection of an extension install
  one of its steps or Invokes calls, a connection of the install a granted
  projected workflow (`extension.<install>.<id>`) belongs to, or a connection that
  maps an event to a granted workflow. The needs are read from
  `workflow_runtime_dependencies`. Connections are returned as the viewer summary
  whatever the global role, and every write stays refused by the project-level
  permission (the project itself holds read access only). Everything else is
  hidden; one item asked for by id is answered as not found.
- An item that belongs to no workflow and is not configuration (direct external
  effects of extension page actions, `source_type = 'api_action'`) is out of reach,
  like a run without a workflow.
- Fail closed: when the dependency read fails, no configuration is shown.

#### 8c. Custom roles and the place-level ceiling (2026-11-28)

People are given work by place: a freelancer can be a viewer in the company and
run and control the workflows of one project. 8a and 8b allow only `operator` and
`viewer` in a place and keep the person's own role as the ceiling, so that cannot be
expressed. This amends 8a/8b; their other rules (durable limit row, admins never
limited, fail closed, a limit applies only in its account, limits kept after the
entitlement ends) stand.

**Two classes of permissions.** Each catalogue permission carries `place_level`
(`core/application/auth/permissions.py`, `PLACE_LEVEL_PERMISSION_KEYS`):

| Class | Permissions | Meaning |
|---|---|---|
| Place level | the reads `jobs.read`, `projects.read`, `workflows.read`, `reports.read`, `notify.read`, `secrets.read`, the work in a place: `workflows.run`, `approvals.decide`, `jobs.write`, `reports.write`, `notify.dispatch`, `extensions.use`, and, within a workflow's places only (below), `workflows.manage` and `secrets.project.manage` | Can be held in a workspace, a project or a workflow |
| Account level | everything else: `account.*`, `platform.*`, `users.manage`, `settings.manage`, `extensions.read`, `extensions.manage`, `secrets.value.write`, `secrets.delete`, `secrets.approve`, and what several places share: `registry.read`, `registry.manage`, `projects.write`, `workspaces.manage`, `jobs.manage`, `secrets.bind` | Act on the whole account, or on something several places share (the registry, project and workspace configuration such as workflow links, policy, providers and data connections, which company secret is used, workers) |

A grant on a place never carries an account-level permission, whatever role it
names.

**Place roles.** An account may define its own roles: a row in `roles` with
`account_id` set and `is_system` false, and its place-level keys in
`role_permissions` (the "private edition roles on top of these tables" of item 8).
Core gives each a key `place_<32 hex>`; its name (`label`) is unique within the
account. A place role:

- holds only place-level permissions; saving one with an account-level or unknown
  key is refused;
- is held only through a grant on a place, or as the role a limit gives the whole
  account (`scoped_role_users.account_role_id`, below); never as a person's own role
  in the account (the users API accepts only system roles), and
  `load_role_permissions` never reads it;
- of another account is never read for a grant, and a grant naming one is refused;
- can be changed by an account administrator (`users.manage`) through the scoped
  roles port; the change applies to every holder from their next request. A role
  still granted cannot be deleted. Every save and delete is audited
  (`auth_place_role_save`, `auth_place_role_delete`) in its own transaction.

**The whole account as a place.** A grant may name the caller's account
(`{scope: "account", role}`), stored on the limit row. It covers every live
workspace of the account without a grant of its own, workspaces created later
included, as the least specific grant: workflow, then project, then workspace, then
account.

**The ceiling.** In each place of a limited person:

- a system role (`operator`, `viewer`) is capped by the person's own role, as before;
- a place role holds its place-level permissions. When the account holds the
  `scoped_roles` entitlement, these may reach **above** the person's own role, in its
  places only (a viewer of the company can run and control the workflows of project X).
  Without the entitlement, or when it cannot be read, a place role is capped by the
  person's own role exactly like a system role: behaviour without the feature is
  unchanged, and an uncertain answer only narrows.
- A personal token keeps its scopes: a place role reaches only the place-level
  permissions the token's scopes grant (`place_role_cap`).
- Admins are still never limited, so nobody is ever limited below or lifted above an
  administrator; the people-management permissions (`users.manage`) are account
  level, so no place role can touch another person's access, the owner's included.

**Where it is checked.** The middleware computes per-place permissions as before
(`scoped_places`, now with `place_role_cap`) and records `place_only_permissions`:
place-level keys held in some place but not by the person's own role. A request whose
permission the person's own role lacks goes on only when the route is an entry of
`PLACE_ROUTES` (`core/application/auth/place_routes.py`) with that very route
permission, and the entry's `lifted_by` permission is in `place_only_permissions`
(`place_only_route_allowed`). Nothing is trusted by prefix: each entry names one
method, one path pattern, the route table's permission, the permission that lifts it
and how its place is then checked (`kind`):

- `project`: the path names the project; the middleware checks `lifted_by` in that
  project, or in the workflow the path or body names (workflow preview, notification
  dispatch, resolving an extension's external effect, a project's own secrets, and
  choosing one of them for a workflow input);
- `service`: a write whose service checks the project it acts on with `lifted_by`
  (starting a run, deciding an approval, controlling a job, generating a report, an
  extension action; `SERVICE_CHECKED_PROJECT_WRITES`). The Builder's run route
  (`POST /api/workflows/<id>/run`) still needs a browser session; besides an
  administrator or operator, it admits a person whose role in the run's project (or
  workflow) holds `workflows.run`;
- `workflow`, `create`, `catalogue`: changing a workflow, creating one, and the step
  catalogue the editor reads (below). A `workflow` request found within its places
  is marked on the request (`workflow_lifted_within_places`), so a route that
  otherwise sends a person limited to places to a project-qualified path (validation,
  contract validation, suggestions, canvas notes), or hides a workflow they cannot read
  the registry for (the editor's reads: the workflow, its graph, contract, history,
  diff, variables and step reads), serves that workflow. Statistics and kept test
  outputs, which have no project partition, stay closed to them.

**The workflow editor of a place (2026-12-22).** `workflows.manage` held through a
role of a place now reaches the whole editor of a workflow within the person's places,
not the API alone:

- `list`: `GET /api/workflows` goes on (a viewer included) and lists, beside what the
  person's own `registry.read` shows, the workflows whose every linked project holds
  `workflows.manage` for them (`place_manageable_workflow_ids`, the rule of a change
  read without the lock); a workflow linked to no project or shared outside the places
  is not added. Every row carries `can_manage` for every caller (an administrator:
  every workflow but a platform template).
- `workflow` also covers the editor's reads of the workflow's export policy, linked
  projects, triggers and reactions, and its test runs, simulations, kept test outputs,
  triggers, webhooks and reactions; a test run lifted this way runs only in a project
  holding `workflows.manage`.
- `catalogue` also covers callable workflows (those within the places added), the
  state of a test run (`GET /api/workflows/test-runs/<id>`, read only for a workflow
  within the places), and the pick lists of agents, published blocks and saved queries,
  which a lifted read answers with identity and naming only (`place_pick_list`): never
  a prompt, configuration or query text.

Secret defaults of inputs, sample files, cloning, converting a group into a child
workflow, hooks, connection slots, imports and the other registry pages stay the
administrator's. The interface follows the same rule: such a person gets a Registry
section holding Workflows only, Create workflow in one of their projects, and the
builder for the rows the server marks `can_manage`.

**Every place-level permission in the interface (2026-12-22).** The interface offers
each place-level permission where a role of a place holds it, and only there; no new
route is lifted and no read is lifted for this, because the reads it needs
(`jobs.read`, `projects.read`, `notify.read`, `reports.read`, `secrets.read`) are held
through the person's own role (a viewer holds every read but `registry.read`):

- `workflows.run`, `jobs.write`, `reports.write`, `reports.read`: decided in the
  workflow's place on the section pages: Run and Send again, Acknowledge, Cancel and
  Restart of a job (by its state, as on the job page), Generate report and the report
  download; the link to the full job page with `jobs.read` or `jobs.write` there. The
  Jobs list offers Cancel on the rows whose place holds `jobs.write`.
- `approvals.decide`: `GET /api/v2/jobs/<id>/review` answers `decide` for a person
  limited to places by `approvals.decide` in the place of the job holding the approval
  (the gate's own `can_decide` refusing first), not by their own role; the job page's
  review decides on `approvals.decide` in the job's place, apart from `jobs.write`.
- `notify.dispatch`: Send notification on the project's Notifications tab (the API
  needs the job the event is about).
- `secrets.project.manage`: a Secrets tab on the project page lists the project's own
  secrets with `secrets.read` and creates, replaces and deletes them with
  `secrets.project.manage`; a limited person's secret picker of a workflow input lists
  and creates only the project's own secrets. Binding needs the person's own
  `secrets.bind` or `secrets.project.manage` in the workflow's place; approving the use
  of secrets stays the person's own `secrets.approve`.
- `extensions.use`: an extension page's actions follow the selected project's place;
  the page no longer asks for the registry reads (archive capability, OAuth callbacks)
  a person without `registry.read` would be refused.
- `secrets.read`: the Secrets page opens read-only (names and use, no value, nothing to
  create, change or delete).
- The project page shows such a person only the tabs their role there lets them use
  (overview and history with `projects.read`, the workflows' secrets with a binding
  right, notifications with `notify.read` or `notify.dispatch`, the project's secrets
  with `secrets.read`); their sections menu reaches it.

**Company sections (2026-12-23).** Building a workflow needs the agents, skills, tools,
guardrails and datasets it is made of, and the extensions they come from. Six
place-level permissions open them: `agents.manage`, `skills.manage`, `tools.manage`,
`guardrails.manage`, `datasets.manage` and `extensions.request`. They are place level
only in who may hold them: the objects belong to the whole company, so each one held in
any place opens its section for the company (`kind` `company`), and a change is seen by
every project of the company. An administrator who gives such a role accepts that.

- A section covers its list, detail, create, change, enable, clone and delete routes
  and its history. Restoring a revision, categories, fields and data contracts, data
  connections, MCP connectors, published blocks, secrets and workspaces stay the
  administrator's. The lists a section's pages choose from are read with it; a data
  connection and an agent are then answered as a pick list, never with settings.
- Platform objects (no account) stay read only to a role, in the installation account
  too: only its administrator changes what every company uses.
- Datasets belong to projects, so a role sees and changes those of the projects it
  reaches, links only such projects, and leaves the dataset's other projects as they
  are. It turns off or deletes only a dataset no other project uses, and one for every
  project of a workspace needs `datasets.manage` in that workspace.
- `extensions.request` reads the extension catalog, asks for an install and turns on
  for the company an extension the server already has (ADR 0084 section 7). Installing,
  updating, removing, turning off and settings stay the administrator's.
- The interface shows Jobs to a person who builds workflows, and each section and
  Extensions to a person whose role holds its permission, whatever workspace is
  selected.
- A token needs `admin:all`, as for `registry.manage`.

**The builder's reads of a place (2026-12-23).** Two reads the builder of a workflow
within the person's places makes were still refused:

- `GET /api/projects/<id>/workflows` (the workflows a project links) is lifted as kind
  `project` by `workflows.manage` held in that project. Changing the links
  (`PUT /api/projects/<id>/workflows`) stays the administrator's: the builder hides
  Link project for Test Run and the Projects tab of a workflow is read-only for such a
  person, listing only the projects where they hold `workflows.manage`; hooks of a
  workflow (where-used) are not asked for.
- `GET /api/workflows/<id>/kept-test-outputs` answers a person limited to places when
  the middleware lifted the read for that workflow within their places, or, when their
  own role let it through, when every place of the workflow holds `workflows.manage`
  for them (`place_manageable_workflow_ids`), as their changes of kept outputs already
  do; every other person limited to places still gets 404. This replaces "statistics
  and kept test outputs stay closed to them" for kept test outputs; statistics stay
  closed.
- A job report (`POST /api/reports/generate`, `job_summary` and
  `job_usage_breakdown`, and reading a stored one) checks `reports.write`
  (`reports.read`) in the place of the job read through the job query service, with
  its access checks. It used to read the job through the reporting store, which holds
  no jobs, so a person limited to places was refused the report of every job.
- The narrowest grant decides a workflow's reads as its changes (workflow, project,
  workspace, company). A person whose own role allows a `workflow` read (an
  operator's `registry.read`) has that read checked within their places too: when
  every place of the workflow holds the route's `lifted_by` for them the request is
  marked like a lifted one and the route serves the workflow (a workflow they just
  created through a role of a place); otherwise their own role decides as before.
  Creating a workflow without a project is refused (400) to a person limited to
  places; the insert and the project link stay in one transaction.

Every "may do this somewhere" gate of a person limited to places (the Registry →
Workflows entry, Create workflow and its project picker, the Jobs list's Cancel)
counts only the projects of the selected workspace: the bootstrap names the workspace
of each reachable project (`project_workspace_ids`), and switching the workspace
updates the shell without a reload. The workflow list already keeps the selected
workspace (`workspace_id`).

A read without a project in its path is checked by its service in the place it
reads: a stored report (`GET /api/reports/<id>`) needs `reports.read` in the
report's project (in the job's project for a job report, in every reached project
for a report across projects), as a run needs `jobs.read` there.

`extensions.read` is account level (2026-12-16): an installed extension is the
account's, and no route reads it in a place. Migration
`20261216120000_place_roles_without_extension_details.sql` removes it from stored
place roles; Core never held it in a place anyway, and the place role was refused
when saved again with it.

**No access below a place that gives it (2026-12-16).** A grant whose place role
holds no permission at all takes its place out of reach, and the nearest grant still
decides (workflow, then project, then workspace, then the whole account): such a grant
on a workspace or a project hides it, lists and search included, unless a more
specific grant inside it gives access; on a workflow it hides that workflow. A project
still covered from above with a workflow taken out is reached through its other live
workflows only, exactly as a project reached through workflow grants (the project
itself holds the container role); the links are read on every request, so a workflow
linked later keeps the covering role. A whole-account grant of such a role gives
nothing outside the places with a grant of their own. No schema change: the role is an
ordinary place role without permissions (`grants_no_access`,
`core/application/auth/scoped_assignments.py`). The check fails closed as before.

An assigned approver of an Approval step (ADR 0082 §3a) whose place grants do not
reach the step's workflow still receives that approval and decides it: the queue
(`GET /api/jobs/awaiting-approval`), the gate (`GET /api/jobs/<id>/approval`) and the
decision (`POST /api/approvals/<thread>`) admit a person listed among the approvers of
the step the job waits on, and nothing else of the run, the workflow or the project.
Their own role in the account must still hold `approvals.decide`, as for every
assigned approver.

Every other route, under `/api/projects/<id>` (restoring a project revision, changing
the project, workflow links, hooks, connection slots, a typed secret value, imports,
drafts) or account-wide, keeps the refusal of the person's own role. A unit test
enumerates every route of the assembled application and fails when a route is lifted
that the reviewed list in the test does not name, when an entry matches no real route,
or when an entry's permission is not the route table's permission for the routes it
matches. The lift is decided on the decoded path the router matches (ASGI
`scope["path"]`); a path holding `?` or `#` once decoded is never lifted. Fail
closed: when the limit cannot be read, 503 as before.

**Workflows within places (2026-12-15).** A workflow belongs to the account; its
*places* are the projects it is linked to (`project_workflows` rows of the account
not deleted, disabled ones included). Through a role of a place a person may read,
change, turn on or off, restore a revision of, and move to the trash a workflow only
while it is linked to at least one project and they hold `workflows.manage` for it in
**every** one of those projects (the most specific grant decides in each:
`auth/workflow_places.py`, `projects_holding`). A workflow linked to no project, or to
any project outside their places, stays with their own role (403 "This workflow is
used outside your places"). Creating one needs `workflows.manage` in the project the
JSON body names (`project_id`, read once by the middleware and replayed to the route;
only `application/json`, at most 1 MB, no surrounding blanks); the route creates the
workflow and links it to that project in one transaction. Not offered through a
place: linking a workflow to projects, hooks, connection slots, triggers and webhooks,
secret defaults of inputs, sample files, cloning, converting a group into a child
workflow, test runs, imports, and the registry. Platform workflows are never in a
place: a link names a workflow of the project's own account.

Links can change while a request runs, so the check holds a transaction advisory lock
on the workflow, key `(hashtext('flow-steward:workflow-places'),
hashtext('<account>/<workflow id>'))`, taken shared by the check (checks do not wait
for each other) on a dedicated connection and thread from before the links are read
until the request has run. The trigger `trg_project_workflows_places_lock` takes the
same lock exclusively whenever a link becomes live (a new link, or a deleted one
brought back), so a new place is added only before the check or after the change
commits; it tries for about five seconds, then the link fails closed with SQLSTATE
`55P03`. Removing a link takes no lock: it only narrows. A guard that cannot be
opened answers 503; only an answer of exactly "within the places" lets the request
go on.

**A project's own stored secrets (2026-12-15).** `catalog_secrets.project_id` names
the project that owns a secret; `NULL` is a secret of the company. The new place-level
permission `secrets.project.manage` (token scope `secrets:write`) lets a person,
through a role of a place, create a secret of a project where they hold it, replace
its value and delete it (`/api/projects/<id>/secrets`, `.../secrets/<id>/value`,
`.../secrets/<id>`; `core/application/secrets/service_project_secrets.py`). A
secret of the company or of another project answers 404 there. Deleting a used
secret is refused, as without a plan revision in the company catalogue; a value kept
by an external secret backend is changed by an administrator. Through a role of a
place a value is replaced only while every use of the secret is within the person's
places (a connection of a project where they hold the permission, or the input of a
workflow within its places): an administrator may bind a project's secret elsewhere,
and a new value would then reach places the person does not hold. The secret row is
locked, so no binding is added meanwhile. A person limited to
places holds `secrets.project.manage` only where a place gives it, whatever their own
role holds; without a limit the own role decides. No operation returns a value.

Choosing a secret for a workflow's secret input (`PUT`/`DELETE
/api/projects/<id>/workflows/<workflow>/secret-bindings/<field>`, route permission
`secrets.bind`) through a role of a place needs `secrets.project.manage` for that
workflow in the request's project, and, in the write's transaction and under the
workflow's places lock, the workflow within those places and the chosen (or removed)
secret owned by a project where the person holds it. A limited person choosing with
`secrets.bind` needs it from their own role and from the place; a token scope never
stands in for a role its owner lacks. Typing a value into a secret input, company
secrets and approving any use of a secret (`secrets.approve`) stay with the own role.

The foreign key `catalog_secrets_project_account_fkey` (`(project_id, account_id)`
to `projects(id, account_id)`) keeps the owner in the secret's own account. A trashed
project keeps its secrets, out of reach of a role of the place until it is restored.
Deleting the project for good sets `project_id` to `NULL` (`ON DELETE SET NULL
(project_id)`): the secret becomes the company's, so one bound outside the project is
never left dangling or deleted with it, and an administrator removes it, with every
place it is used, through the company catalogue's delete plan.

**Interfaces.** The bootstrap sends `place_only_permissions` (a sorted list, `null`
without a limit); the interface lets per-place keys reach above `permissions` by
these keys only. MCP discovery stays at the account level: `tools/list` filters by the
person's own role in the token's account (item 4), so a tool that only a place role
allows is not listed, while a call made through the API with the person's token is
decided per place like any other request.

Migration `20261215130000_place_roles.sql` adds `roles.account_id`,
`ux_roles_account_label` and `scoped_role_users.account_role_id`.
Migration `20261215140000_workflow_places_lock.sql` adds the function
`project_workflows_lock_places` and its trigger, clears a `catalog_secrets.project_id`
that names no project of the secret's account, and adds
`catalog_secrets_project_account_fkey` and `idx_catalog_secrets_project`.

### Change to ADR 0066

The item "Do not add unused policy registries, membership tables, configuration
switches or user-facing controls in anticipation of that work" no longer
forbids `role_permissions`, the system role flag and the optional role
assignment scope from this ADR. The rest of ADR 0066 stands: roles are global,
there is one team trust zone, and open source has no per-project assignments
and no user-facing permission editors.

## Compatibility

- Role behaviour does not change: the migration carries over today's matrix,
  and the section 6 test compares it with the old list.
- Tokens keep their scopes and patterns (`jobs:*`, `*:read`, `admin:all`). An
  existing personal token whose scopes are wider than its owner's permissions
  acts within the owner's permissions after the transition. This is a
  tightening, not a widening; it is listed in the release notes.
- Service accounts and extension runtime grants do not change.
- 0.9.x installations get the tables through a migration; `user_roles` data is
  kept.

## Rejected options

- **Keep permissions only in code.** The divergence between UI, API and MCP
  would remain, and the private edition would need core rework.
- **Store the permission catalogue itself in the database.** A key without a
  check in code means nothing; this creates permissions that look configured
  but do not work.
- **An external policy engine (OPA, Casbin).** Excessive for three roles and
  global assignment; it can be plugged in later behind the same
  `effective_permissions` function.
- **Enable per-project assignments in open source now.** It contradicts the
  single trust zone of ADR 0066 and the community has not asked for it; the
  schema and checks are ready, enabling them is a separate decision.

## Implementation plan

1. The permission catalogue and the `effective_permissions` function (still
   reading permissions from code); the test matrix on current behaviour.
2. Tables and the migration with system roles; the function reads permissions
   from the database; the test comparing with the old list.
3. HTTP routes on the "route → permission" table; removal of `operator_work.py`
   and the list of admin-only routes.
4. MCP tools on the same keys.
5. `permissions` in bootstrap; the interface without `CAPABILITY_ROLES`.
6. One-button agent connection for operator and viewer.
7. One system role per user: form, CLI, server, migration.
8. Scope columns in `user_roles` (`workspace_id`, `project_id`, `workflow_id`),
   `effective_permissions` with a resource, rejection of scoped assignments in
   open source.

## Definition of done

- Code has one list of permissions; `CAPABILITY_ROLES` and `operator_work.py`
  are removed.
- The test matrix passes for all routes and MCP tools; a write route without a
  permission fails the test.
- For each system role, the UI, API and MCP give the same answer for the same
  actions.
- Operator and viewer connect an AI agent with one button and no choices; the
  token is not wider than the owner's permissions.
- Upgrading a 0.9.x installation keeps users and their roles; role behaviour
  does not change.
- The user form and the CLI assign one system role; users with several system
  roles keep the highest after the migration.

## Existing owners

- [Roles, tokens and middleware](../../../core/application/auth/auth_http_runtime.py).
- [Operator writes](../../../core/application/auth/operator_work.py).
- [Admin-only routes](../../../core/application/auth/config.py).
- [Scope matching](../../../core/application/auth/scope_contracts.py).
- [MCP tool scopes](../../../core/entrypoints/mcp/server_tool_scopes.py).
- [Agent access presets](../../../core/application/auth/agent_access_presets.py).
- [Permissions in the interface](../../../assets/frontend/src/lib/auth/capabilities.ts).
- Tables `roles`, `user_roles`: `db/schema/001_schema_part_04.sql`.
