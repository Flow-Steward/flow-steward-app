# Flow Steward Developer

[Flow Steward](https://flowsteward.org/) is a self-hosted, open-source platform
for AI workflow automation with visual workflows, human approvals, extensions
and MCP. See the
[extension documentation](https://docs.flowsteward.org/docs/developer/extensions)
and the [published extensions](https://flowsteward.org/extensions/).

Agent skills for developers who build Flow Steward extensions, and for anyone who
wants an existing system described so that agents can build on it. They work from
a terminal with the existing Flow Steward CLI, the extension SDK, Git and Docker;
describing a system needs none of these.
They need no Flow Steward MCP connection and no token.

| Skill | Use |
| --- | --- |
| `flow-steward-extension-authoring` | Build or change an extension against the target release's manifest, SDK and CLI lifecycle, and validate and test it. |
| `flow-steward-publish-extension` | Release an extension, and later versions, and list it in the public catalog `Flow-Steward/extensions`. |
| `flow-steward-describe-system` | Study a system from its code, schema, documents or API and write its description, one card per fact with its source, checked and ready to import into a knowledge base. |
| `flow-steward-report-issue` | Report a bug or request a feature on GitHub with the System Diagnostics report. |

Each skill carries its own rules. Files in your Flow Steward checkout and the
catalog's README are reference for exact field names and limits.

## Before you start

You prepare these yourself; the skills do not install them:

- A client that can run terminal commands and edit files.
- Git, Docker with Compose v2, and a Flow Steward application checkout
  installed in the Development environment for validation and tests.
- GitHub access through your client's own GitHub tools or the `gh` CLI for
  releases, catalog entries and issues.
- To describe a system: only its sources and Python 3.9 or later.

When one of them is missing, the skills say which step it blocks instead of
working around it. This package contains no address, token or server
configuration.

## Install

From a plugin directory, install it as that directory describes. The
[installation guide](https://github.com/Flow-Steward/flow-steward-app/blob/main/docs/agent-skills/INSTALL-DEVELOPER.md)
covers the release archives, local folders, updates and removal for every
supported client.

## What it does on your computer

- It creates and edits files in the extension folder you work on.
- It runs the Flow Steward CLI and quality gate from the checkout you already
  have. They check and package the extension in Docker containers.
- `extensions lock-deps` and `bundle --with-wheels` download the Python packages
  your own extension lists, only when it lists any.
- It asks before it installs an extension into your Flow Steward, pushes a tag,
  or creates a release, a catalog entry or an issue on GitHub.

It does not install Flow Steward, Git hooks, system packages or other plugins,
and it does not change your AI client's settings.

## Try it

- "Create an extension that reads orders from our ERP."
- "Validate and test this extension and explain what fails."
- "Publish version 1.2.0 of this extension to the catalog."
- "Describe our booking system from this repository."
- "Report this error to the Flow Steward maintainers."

## Data and privacy

The package holds instructions only: no telemetry, scripts, hooks, address or
token, and it stores no data. The agent reads your local checkout and extension
folders and the output of the tools it runs, and this becomes part of your
conversation with your AI client. Releases, catalog entries and issues go to
GitHub only when you ask. The full statement is in
[data handling](https://github.com/Flow-Steward/flow-steward-app/blob/main/docs/agent-skills/publishing/data-handling.md).

## Links

- Website: [flowsteward.org](https://flowsteward.org/)
- Documentation: [extensions](https://docs.flowsteward.org/docs/developer/extensions)
- Support: [GitHub issues](https://github.com/Flow-Steward/flow-steward-app/issues)
- [Privacy policy](https://flowsteward.org/privacy-policy/) and
  [terms](https://flowsteward.org/terms-and-conditions/)

## Source

In the application repository this package lives in
`docs/agent-skills/flow-steward-developer`. Its manifests and icon are generated
from `docs/agent-skills/packages.json` and the product icon, and its
`skills/flow-steward-report-issue` is a copy of
`docs/agent-skills/shared/skills/flow-steward-report-issue`, which both
packages ship: change the source and run
`infra/tooling/agent-skills/sync_packages.py`, never the generated file. A unit
test fails when a generated file differs from its source. Release archives are
built from a committed revision with `infra/tooling/agent-skills/build_release.py`.
