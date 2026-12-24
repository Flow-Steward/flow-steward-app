# System Knowledge Standard

How an existing system (a CRM, shop, ERP, database or service) is described, so that people and
agents can build correct workflows, reports and queries on it. A description is written by the
`flow-steward-describe-system` skill or by hand, and lives in a knowledge base of the kind
"system" (ADR 0086 §5).

## Where the Rules Live

The fields, and which of them are required, are data in one file per version:
[`core/application/knowledge_base/standards/v1.yaml`](../../core/application/knowledge_base/standards/v1.yaml).
This document says what they mean and how a version changes. When the two differ, the file is right.

One module reads, checks and writes descriptions:
`core/application/knowledge_base/system_standard.py`. The interface, the assistant tools and the
skill use it. The skill ships an exact copy of the module and of the versions, written by
`infra/tooling/agent-skills/sync_packages.py`; a unit test compares them. The module `MUST NOT`
import anything outside the Python standard library, so that the copy runs without Flow Steward.

## Cards

| Type | Key | Its text | Required fields |
| --- | --- | --- | --- |
| System | `system.name` | Purpose | Environments, connection, dataset |
| Entity | `entity.name` | Meaning | Where it is stored, key fields, status values |
| Relation | `relation.from-to` | Meaning | From, to, linked fields, how many, risk of counting twice |
| Measure or rule | `rule.name` | Definition | Unit, exclusions, time zone and period, an example with an answer |
| Operation | `operation.name` | Purpose | Whether it reads or changes, extension or API, the call |

- The key `MUST` stay the same when a thing gets another name. An import finds the card by its key,
  so a renamed entity is the same card and not a second one.
- `exchanges` on the card of the system says which other systems it passes data to or gets data
  from: what, in which direction, through what, how often, which fields match on both sides and
  which system is right when they differ. The other system has a base of its own and is named by the
  key of its card. It `MAY` be not described yet, or closed to the reader: nothing checks that it is
  there, and nothing tells a reader about a base they cannot open.
- An operation lists its inputs and what it returns as rows: the name, where the value goes, the
  type, whether it is required, and the meaning with the allowed values. `limits` says how to read the
  next page. The way to sign in is never written. A whole specification is kept as a file of the
  base, and the source of the card names the file and the operation in it.
- Nothing compares an HTTP step of a workflow with the specification. Whoever builds the step
  reads the card, and tests the step.
- A field that names another card holds its key. The links between cards in the knowledge base
  follow these fields.
- An administrator cannot change the fields. Tags, categories, an own card type, links and review
  dates can be added in the knowledge base, and an import leaves them alone.

## What Is Known and What Is Not

- Every filled field `MUST` be named under `about` of a source: a place in the code, the
  schema, a document, a dataset, an API or the word of the owner, with its revision when it differs
  from the one in the manifest.
- What no source confirms is not guessed. It is a question under `unknown`, and then the field
  `MAY` stay empty.
- `not_applicable` names required fields that make no sense for the card.
- A required field is complete in one of these three ways only.

A description `MUST NOT` hold passwords, keys, rows of customers or source code. Passwords and
keys stop the check. Email addresses and long pieces of code are pointed out.

## The Folder

```text
system-knowledge.yaml       the manifest
cards/entity.booking.md     one file per card, named by its key
```

The manifest has the version of the standard, the system, the one environment that was studied, the
revision and the day, what was studied and what was not. A card is its fields between two `---`
lines, and then its text.

`studied_from` in the manifest lists the places to look at when the description is brought up to date:
a repository, a page of the documentation, a file of the base, an API specification, a
documentation service, a snapshot of the structure. It is not the `sources` of the cards, which prove
single statements. The `revision` of the manifest is that of the main source. A row without a
`version` follows it, so a workflow that only moves `revision` leaves the list correct. An
address with a password, a token or a signature is refused.

The files are the part of YAML that the module reads: maps, lists, quoted and plain text, `|` and
`>` blocks, and short `[lists]`. Every value is text, so a status `010` stays `010`. What Flow
Steward writes is read as the same texts by any YAML reader.

A complete example is in
[`flow-steward-describe-system/example`](../agent-skills/flow-steward-developer/skills/flow-steward-describe-system/example/system-knowledge.yaml).

## In a Knowledge Base

- One base holds one system in one environment.
- An import shows what is new, changed, unchanged and missing, and then makes one draft. The draft
  is published as a whole, together with the manifest, which is kept on the card of the system.
- A card that is missing from the folder is never deleted. It is marked, it is not found by search
  and not listed to assistants, until its owner unpublishes it or decides to keep it.
- The export gives the same folder back. Marked cards are left out.

## A New Version

- A released version `MUST NOT` change. A test compares the fields of `v1.yaml` with
  `tests/fixtures/system_knowledge/v1/structure.json` and imports the folder beside it, which is a copy
  of the example as it was first released. Labels and hints `MAY` be reworded.
- When that test fails: as long as no released Flow Steward contains this standard, update the fixture
  on purpose, in the same commit, and raise the version of the Developer plugin. From that release on
  leave `v1.yaml` and the fixture as they are and make a new version.
- A change of the fields is a new file, `v2.yaml`, beside the earlier ones, which stay.
- Descriptions by an earlier version `MUST` keep working. The check lists what to add for the newest
  one, card by card.
- The new file is added to `infra/docker/source-slices/{app,compact,worker}.json`, and
  `sync_packages.py` copies it into the skill.
