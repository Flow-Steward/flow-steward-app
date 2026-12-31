# ADR 0040: Execution-attempt output contracts and internal producer receipts

- Status: Accepted
- Date: 2026-10-24
- Related: ADR 0035 (workflow interface), ADR 0038 (pinned run definition)

## Context

A diagnostic artifact with the same name as a workflow output could satisfy the
workflow interface without any declaration by its producer. Looking up current
registry declarations at completion would reinterpret results after registry edits.
Workflow definitions are admission-pinned; external execution dependencies are
resolved for each attempt. The approved Task33 decision uses that same lifetime.

## Decision

The application registry owns a detached canonical output contract value. Readiness
and execution share the established published-block selection scores and tie order,
filtered to global or current-account rows. An applicable enabled published block's
exposed outputs are the entire surface, including an empty surface. An explicit
unavailable block fails resolution. Without a block, the selected authorized Skill
(including schema-only properties), genuine Agent-own fields, and legacy manifest
own output names form the contract. Source-erased inherited fields, other Skills,
tool diagnostics and mapping targets do not confer direct artifact authority.
Conflicting declaration types and failed lookups fail before Agent invocation.
Generic registry `json` retains its unknown/scalar-compatible producer-readiness
tag and JSON value validation; an authored or schema-only object stays precise.
Each normalized declaration captures two detached schema views in the digest:
`contract_schema` for declaration validation and `response_schema` for provider
formatting. Both PromptAgent and wrapper checks consume the first; the provider
response-format builder consumes the second. The existing pure format helper is
shared: legacy `json` requests object with additional properties, and `list`
requests an array of strings. Those formatting defaults do not invent validation
constraints: generic JSON scalars and generic lists remain accepted. Authored
schemas retain their exact constraints in both views. Schema-only unions and
compositions retain those exact constraints; when no single non-null type describes
them, readiness uses the existing unknown JSON classification. No first union
member or absent top-level type invents a narrower declaration. Direct non-workflow callers
retain their existing validation and format defaults.

Linked Data Contracts are read once at capture, with existing availability and
account scope checks. Their authored constraints stay precise, including external
derived contracts. Only a `derived` contract with `derived_from_kind=field_shape`,
an exact field-name reference, matching generic `json`/`list` kind, and schema
identical to the existing generated default is treated as formatting metadata.
Legacy Skill metadata aliases are normalized only when the host row's complete
schema equals its existing contract-schema builder applied to those rows. The
comparison ignores `required`, provided it names only declared outputs: skills
saved without the flag stored required rows beside a schema that omitted them
(2026-12-31 amendment). Manual invalid JSON Schema remains a resolution error.
An unusable declaration is reported as the validation issue
`workflow.step_output_contract_invalid`, which refuses a definition change even
on a disabled workflow; a failed lookup stays a server error. Neither receipt consumers
nor terminal collection reload these linked declarations.

Authored output descriptions are captured as presentation metadata in the same
immutable value and digest. Published blocks share the existing notes, field
description, then display-name fallback; Skill and Agent-own rows preserve their
authored descriptions, schema-only fields preserve their schema annotation, and
legacy name-only outputs have no invented description. Duplicate declarations keep
the first nonempty description. Editor projections never mark authored text as
localized platform copy. The existing response helper supplies a top-level
description only when the authored schema has none; validation schemas remain
exact. Response-view merge comparisons ignore only this top-level description
annotation when distinguishing formatting defaults from authored constraints;
all real constraints and an authored schema description remain intact. When
constraint shapes match, intact response/declaration equality distinguishes an
authored schema annotation from injected row text: the authored annotation wins
in the response view in either merge order, while editor metadata retains its
first nonempty row description.

The host wrapper captures once before invocation. Output prompt guidance, the
phase-result response schema, PromptAgent checks and wrapper checks consume that
same immutable value. Input guidance and authored system/Skill instructions remain
under their existing owners. Legacy direct callers keep their existing behavior.

A successful validated Agent message may carry an additive internal
`output_contract` receipt, version `agent_output_contract_v1`. It contains canonical
normalized declaration content and its digest, verified workflow definition digest
and snapshot identity, job, exact step/execution/attempt, and actual Agent/Skill.
The host constructs it; Agent metadata and model artifacts cannot populate it.
Values remain in `artifacts`. No SQL or admission snapshot protocol changes are needed.

Terminal validation retains its verified pinned definition and passes producer
context to collection. A bare artifact is eligible only with a matching receipt,
pass status, declared exact name and pinned producer binding. Runtime participants
remain supported; a completed producer need not be the terminal cursor. Collection
does not reload current registry contracts. Rejected direct candidates fall through.

Per-name precedence remains: state outputs, nested workflow-data outputs, workflow
data root, then each message newest first with structured state patch, eligible
direct artifact, and terminal outputs. Presence preserves false, zero, null and empty
values. Explicit structured paths remain supported; this decision does not harden
all state-write ingress. Returned files remain captured artifacts. Invoke keeps
validated child outputs authoritative, including absence of optional outputs.

Canonical MessageBus and checkpoint serialization retain the receipt. Display
redaction may change artifact values, but retains host contract metadata. Public
message and replay projections omit only this metadata and never mutate internal
history. Malformed optional historical receipts lose direct eligibility without
invalidating otherwise valid messages and their explicit structured fallback.

## Consequences

Already-finalized workflow outputs remain unchanged. An active historical message
without a receipt cannot establish a direct-only required output. Restarting or
rerunning with a new validated producer is necessary; today's registry is never
used to backfill historical authority. Fresh step reexecution captures its current
dependencies and publishes a fresh receipt; it does not prove an older contract.
The receipt is host provenance inside the trusted runtime, not a signature or a new
public input/API contract. Real provider and installed-worker acceptance remains a
separate release verification step from fake-provider transport unit coverage.

## Amendment 2026-12-31: a skill describes the structure of its own inputs and outputs

Authors wrote the wanted JSON into skill instructions, because the only way to
declare it was to link a data contract that could not be read or created in the
product. The model then returned malformed or incomplete JSON and nothing checked it.

- A JSON or list input or output of a skill may carry its structure as `schema`
  (JSON Schema) in the admin API, in MCP and in workflow bundles.
- It is stored as a data contract that belongs to that one field:
  `skill_io:<skill_id>:<input|output>:<field>`, `derived_from_kind = 'skill_io'`.
  The runtime already reads the contract of a skill row for native structured output
  and for validation of the output, so the database schema does not change.
- An input is held to its own structure before the model runs, on the value the model
  would be given. A value that does not fit fails the step like a missing required input,
  without a model call. JSON text is read as JSON. The sender is another step or system,
  so keys the structure does not name are accepted, and a field that may be `null` may
  also be left out. An optional input is checked only when it is supplied.
- A shared contract linked to an input stays documentation, as before: installed
  workflows may carry links that nothing ever checked. The editor says so and offers
  an own copy.
- Such a structure is private. Another record cannot link it, the data-contract
  routes and search do not return it, and the public projection does not put it on the
  shared catalog field. Two skills with an output `result` keep separate structures.
- Its life follows the skill: a save writes it, a rename moves it, a clone copies it,
  a revision restores it, and a structure without a field is removed on the next save.
- A linked shared contract stays possible. It is read-only on the skill and is edited,
  for all skills that use it, on its own page.
- The editor writes only the form every provider accepts: `additionalProperties` is
  `false`, every property is in `required`, and an optional field may be `null`. A
  schema with any other rule is shown as text and saved unchanged.
- An error names the field that is wrong (`at 'supplier.name'`, `: missing total`)
  and never its value.

An older release refuses a workflow bundle that carries `schema` on a skill field.
