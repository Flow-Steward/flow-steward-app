# ADR 0049: Verified Semgrep audit distribution

Status: Accepted

## Context

The audit-only Semgrep 1.183.0 distribution pins MCP 1.29.0 and OpenTelemetry
1.37.x. Published fixes require MCP 1.30.0 and OpenTelemetry 1.45.2
(1.45.1 is affected by GHSA-mf5v-w3w3-f6cg, published 2026-11-13), and its
`wcmatch~=8.3` requirement excludes the wcmatch 11.2 fix for GHSA-53pm-wgxf-c6qf
(published 2026-11-20; Semgrep 1.186.0 still requires `wcmatch~=8.3`). The normal
resolver cannot satisfy those fixes together with the upstream metadata. Risk
acceptance is not an acceptable substitute for this task's dependency remediation.
Product runtime dependencies and the scanner's analysis rules are separate concerns.

## Decision

Build `semgrep==1.183.0+fs.1` in the existing isolated audit environment from the
SHA256-pinned official Linux wheel. Change only distribution metadata and RECORD:
replace the MCP requirement with 1.30.0, the OpenTelemetry API/SDK/HTTP exporter
requirements with 1.45.2, instrumentation requirements with 0.66b2, and the
wcmatch requirement with 11.2 (Semgrep calls only `glob.globmatch` with
`GLOBSTAR | DOTGLOB`, which the wcmatch 9-11 breaking changes do not touch). Preserve
all executable and data bytes, wheel tags, and executable permissions. Give the
result an explicit local identity; do not install an incompatible graph over an
upstream pin or suppress `pip check`.

The builder rejects unexpected source hashes, metadata, duplicate or unsafe ZIP
members. A receipt records the original wheel hash and installed file hashes.
Inventory generation validates that receipt and installed Semgrep files before
mapping its local packaging version to the unchanged upstream code version for
advisory lookup. Every other installed package is queried at its actual version.
Audit validation rejects skipped, missing, duplicated, malformed, or substituted
package identities. Upstream Semgrep advisories remain blocking.

The Dockerfile, builder, and inventory policy are quality fingerprint inputs.
The existing registry remains the only owner of scanner and dependency checks.
Compatibility evidence includes `pip check`, MCP registration, tracing lifecycle,
and positive/negative engine scans, followed by repository quality gates.

## Consequences

This is a maintained audit packaging patch, not an upstream-supported dependency
set. Its scope is limited to the disposable audit image. No vulnerability
acceptance or product dependency override is introduced. Remove the patch when
an upstream Semgrep release permits the fixed dependency set; an upstream version
change requires renewed artifact hashes and compatibility validation.

## Amendment (2026-12-24)

Rebuild the same verified Semgrep wheel as `1.183.0+fs.2`, with
`wcmatch==13.0` to address [GHSA-5fhc-4v76-7q52]. Semgrep still declares
`wcmatch~=8.3` upstream. The scanner inventory checks the exact version
reported by PyPI, and the distribution retains the original executable bytes.

[GHSA-5fhc-4v76-7q52]: https://github.com/advisories/GHSA-5fhc-4v76-7q52
