# 0051: Authorized file inputs for agent steps

Status: Proposed

## Context

An upstream connector can return a durable artifact handle, while an ordinary
agent input mapping supplies only a string. Ordinary prompt input summaries are
bounded and therefore cannot represent a complete parsed document. Media also
requires a processing tool or a model transport that understands its content.
A handle in authored state does not establish authority to read an object.

## Decision

Agent steps select files with `override.agent.file_bindings`, a list of named
`state.<path>` selectors. Existing ordinary input mappings retain their behavior.
The nested override uses the existing persistence and portable workflow envelope;
it does not introduce a database column or migration.

The host resolves each selection against canonical artifact metadata and an
invocation-local owner restored independently from the durable job and project.
Account, project and job must match. Runtime objects and file bytes are never
stored in checkpointed workflow state. A child invocation establishes its own
owner; a string naming a parent job does not grant access to parent artifacts.
Returned child files already adopted by the parent use the parent's ownership.

Model-facing file operations address selected names. Authorization, availability,
expiry, declared size and checksum are checked before content is exposed. The
host sends original bytes, including UTF-8 bytes, when the selected transport
supports native file input for that format. When the transport needs text
fallback, the host supplies readable UTF-8 whole within the text budget or in
bounded pages with explicit continuation and EOF. Bytes that fail UTF-8 or text
validation require a native representation. Count, file size, selected total
size, page size and cumulative read budgets are finite. Model context and
iteration limits still constrain how much a run can process.

The selected provider adapter chooses the native representation its endpoint
supports. Built-in providers use the selected SDK and endpoint capabilities.
For provider extensions, the selected installation opts in with the boolean
`runtime.extension_contract_v2.llm_provider.file_content_blocks: true` and
sets `runtime.compatibility.platform_min` to `1.11.0` or later. Core uses the
existing `messages[].content` list for both regular and structured chat, with
plain text and existing tool messages preserved. An adapter whose endpoint has
no native text-file representation can also declare `text_file_fallback: true`
in the same provider block. Its default is `false`, and `true` requires
`file_content_blocks: true`. The example shows all four required fields of a
file block.

```json
{"type":"file","filename":"example.bin","mime_type":"application/octet-stream","base64":"AA=="}
```

The name is the original basename, the MIME type is normalized and `base64`
holds the original bytes. The block contains neither an artifact identifier nor
a storage URL. Authorization and integrity checks precede transmission. The
host applies raw byte limits of 5 MiB per native file and 10 MiB per invocation
before encoding. An invalid block fails with `file_input_invalid`, an oversize
native send with `file_input_too_large`, and a known lack of a representation
with `file_input_unsupported`. Upstream failures follow the provider error
boundary. Adapters construct any endpoint-specific inline encoding from the
authorized bytes. Keep those bytes out of ordinary message text, diagnostics,
prompt traces and model callback records. Adapter capability negotiation uses
the selected transport. Core adds no separate format registry keyed by model
ID.

Authorized uploads to declared workflow file and file-list inputs, including
saved test samples, have no format filter under the stock attachment settings.
Each customized extension or MIME allowlist still applies. Operators can enforce
both configured lists with `FS_WORKFLOW_FILE_USE_ATTACHMENT_ALLOWLIST=1`.
Filename validation, scope, integrity, ZIP inspection, and upload size and
count limits still apply. Generic attachments and public webhooks keep their own
policies. Upload admission is independent of a model's ability to process the
file.

Existing media operations in OpenAI Tools are workflow connector actions. They
require their existing connection, grant and durable external-effect lifecycle;
the generic agent-tool wire is a different protocol. Unsupported media must be
processed in an appropriate preceding connector step, then its text result may
be mapped into the agent. This decision does not add action-to-agent-tool
projection or claim metadata alone constitutes media understanding.

## Consequences

The same input mechanism serves text and other file types without
connector-specific Core branches. Existing provider extensions can keep using
the text path. Large-file processing can need dedicated tools even when a file
fits storage limits. Foreign-job handles fail closed unless a separate durable
adoption or ownership mechanism has established access.

## References

- [Workflow user guide](../../user/workflows.md)
- [Upload and file type configuration](../../user/configuration-reference.md#uploads-and-file-types)
- [Extension manifest standard](../../standards/extension-manifest-standard.yaml)
- [Files returned from steps](0039-workflow-files-returned-from-steps.md)
- [Atomic extension artifact lifecycle](0015-atomic-extension-package-and-artifact-lifecycle.md)
