# Data handling statement

Applies to `flow-steward-operator` 1.1.2 and `flow-steward-developer` 1.1.0. Use this
text for the catalogs' data handling questions and keep it in step with the
packages.

## What the packages are

Each package is Markdown instructions (skills), manifests and an icon. Neither
package contains hooks, MCP server code, telemetry, an address, a token or any
other credential. Neither package stores data.

Operator's `flow-steward-migrate-workflow` skill also has Python scripts and
example workflows. The scripts convert and check workflow files on the user's
computer and send nothing over the network; one of them tests the examples
against a Flow Steward checkout with network connections blocked. The agent
runs them only when the user asks to migrate a workflow. Developer has no
scripts.

## Operator

- **Reads**: the agent reads what your own self-hosted Flow Steward
  installation returns through its MCP server: projects, workflows, agents,
  skills, runs, run results, errors, approvals and reports, and the cards and
  original documents of your knowledge bases. These can contain personal data
  that your automations process or your documents hold. Your access token limits what
  is returned.
- **Where it goes**: from your Flow Steward installation to the AI client you
  use, as part of your conversation. The package adds no other destination.
  The client's own data handling applies to the conversation.
- **Connection settings**: you enter your installation's MCP address and
  personal token in the client. In the Claude plugin the token is a masked
  option kept in the system credential store and deleted on uninstall; in other
  clients it stays in the client configuration you write.
- **GitHub**: only on your request and after you approve the text, the agent
  opens an issue in `Flow-Steward/flow-steward-app` or proposes a workflow
  template to `Flow-Steward/workflows`, through your own GitHub tools or `gh`.
  An issue can carry the System Diagnostics report of your installation, which
  Flow Steward redacts and which you review before attaching.
- **Changes**: creating, changing, enabling and running workflows, agents and
  skills, saving drafts of knowledge cards and storing a document you give the
  agent happen in your installation, only when you ask and only within your
  token's permissions.

## Developer

- **Reads**: files in your local Flow Steward checkout and extension folders,
  and the output of the Flow Steward CLI, Git and Docker on your computer. To
  describe a system, the sources of that system which you name: code, a schema
  export, documents or an API description. The skill asks for no password and
  no data rows, and writes only the description, into a folder on your computer.
- **Where it goes**: to the AI client you use, as part of your conversation.
- **GitHub**: only on your request, the agent creates extension releases,
  proposes catalog entries to `Flow-Steward/extensions` and opens issues in
  `Flow-Steward/flow-steward-app`, through your own GitHub tools or `gh`.
- **Credentials**: none in the package; it needs no Flow Steward token.

## Answers for catalog forms

| Question | Answer |
| --- | --- |
| Does the plugin read or store personal data? | It stores none. Operator lets the agent read data from the user's own Flow Steward installation, which may include personal data processed by the user's automations. Developer reads local source files. |
| Does it send data to services other than its declared connectors? | No service of its own. On the user's explicit request the agent uses the user's GitHub tools to post to the public Flow Steward repositories named above. |
| How long does it keep data? | It keeps nothing. The Claude plugin's stored token is deleted when the plugin is uninstalled. |
| Is it intended for people under 18? | No. It is intended for people who operate or develop a Flow Steward installation. |
| Security contact | `security@flowsteward.org`, as `SECURITY.md` in the repository says. |
| Privacy policy | https://flowsteward.org/privacy-policy/ |
| Support | https://github.com/Flow-Steward/flow-steward-app/issues |
