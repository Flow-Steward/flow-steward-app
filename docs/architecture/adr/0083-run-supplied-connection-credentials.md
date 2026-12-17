# ADR 0083: A connection credential supplied with the run

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0068](0068-connection-slots-for-extension-workflows.md)
- Builds on: [ADR 0057](0057-secret-catalog.md),
  [ADR 0066](0066-global-roles-and-secret-provider-boundary.md)

## Context

A server application can start a workflow through the API and pass a value for a
`secret` input. The value is encrypted at launch and read only at an HTTP or
connector boundary. An HTTP step can already send it in a header. An extension
action that needs a connection cannot use it: its credentials come only from the
saved connection, and ADR 0068 allows no per-run choice.

An application whose users each have their own account at a provider would need
one saved connection per user. Flow Steward would then hold every user's
credential permanently, and each connection that stores a secret needs a
person's approval (ADR 0057).

## Decision

### One connection, its credential from the run

A connector step may name, next to its connection, the secret inputs that supply
the connection's credentials:

```yaml
connection_binding:
  connection_id: conn_…          # or slot: <name>
  secret_inputs:
    user_token: discogs_token    # credential field -> workflow secret input
```

The connection still decides everything else: its address, allowed hosts, write
permission and every other setting. Only fields declared in the connection
type's `secret_schema` can be mapped. A run never supplies configuration.

### Which credential a step uses

1. The run supplied the mapped inputs: the step uses them, and the saved values
   of those fields are not read.
2. The run supplied none of them: the step uses the saved values, as before.
3. Neither exists: the step fails before the extension is called
   (`connection_run_secret_missing`).

A step that maps several fields takes all of them from the run or none. A run
that supplies only some fails (`connection_run_secret_incomplete`): half of one
account's credentials never joins half of another's.

A supplied credential that is wrong fails at the provider. There is no second
attempt with the saved one. A supplied value that is blank is refused at launch
(`workflow.input.secret_blank`), so it can never be read as "not supplied".

An author who must never fall back marks the workflow input as required: the
launch is then refused without it. A connection without a saved value cannot
fall back either.

### A connection without a saved credential

A connection type may require its credentials. `secret_refs.run_supplied` lists
the fields a connection expects from the run; they count as provided when the
connection is saved. Every step that uses such a connection must map them, and
readiness says so before the run. Such a connection has nothing to test, poll or
send with on its own.

### Limits

- The mapped input must be a top-level `secret` input without a configured
  default. A stored default belongs in the connection, where ADR 0057 governs it.
  The runtime accepts only a value supplied by the caller and refuses a reference
  to a stored secret.
- Only a step that calls an extension directly. An action implemented by a
  workflow, or a tool that is not an extension, refuses the mapping: each would
  call with its own saved credential.
- Approval of the connection (ADR 0057) still applies, also when its saved value
  is not read.
- Static credentials only. A connection type with OAuth is refused: its tokens
  are obtained, refreshed and revoked by the grant lifecycle.
- A provider session is neither read from nor saved to the shared connection
  while a run credential is in use. Project state kept per connection is not read
  or written either. Both would otherwise pass between accounts.
- External effects need no new scope: a step's intent key already contains its
  job, so runs of different accounts never share one.
- An exported workflow keeps the mapping, which holds two names. A mapped text that
  is not a declared secret input of the workflow is masked.
- A step result records `credential_source: run` or `connection`, never a value.

### The value does not outlive the run

The encrypted value is carried by the launch envelope, the run's checkpoint and
its replay snapshot. Five minutes after the run has ended, and once every child
run it started has ended, the control process overwrites it in the first two and
deletes the third. A restart after that is refused with a message that asks for a
new launch (`job.run_credential_erased`).

This applies to runs of a workflow that maps `secret_inputs`, to the runs that
passed the value down to them and to the runs they passed it on to. A run that
uses a secret input in any other way keeps its restart, as before. A run stopped
in the middle of a step can still continue, so it keeps the value until it ends.

## Consequences

- The caller sends the credential with every launch, restart and scheduled run.
  Flow Steward's own schedules cannot supply one.
- A credential that expires while a run waits for approval fails at the provider.
- This adds no roles, per-project access or isolation between people. Everyone
  who can read a project still sees all of its runs (ADR 0066). The calling
  application decides which of its users sees which run.
- No extension needs a change.

## Rejected alternatives

- **One saved connection per end user.** Stores every credential permanently and
  needs an approval for each.
- **Falling back after the provider refuses the supplied credential.** The step
  would act in another account.
- **Letting the run supply the address too.** A caller could direct the
  connection's other saved credentials to its own host.
- **A credential as an ordinary action input.** Works only for extensions that
  declare one and bypasses the connection's rules.
