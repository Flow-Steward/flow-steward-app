# Agent skill package compatibility

Which AI clients can use the **Flow Steward Operator** (`flow-steward-operator`)
and **Flow Steward Developer** (`flow-steward-developer`) packages, in which
format, with which setup and limits. Operator package version 1.4.6; Developer
package version 1.2.0. Client documentation checked on 2026-10-31.

Every setup connects to **your own** Flow Steward installation. No released
package contains an address, a token or a demonstration server, and no catalog
listing replaces your address with a fixed one. Only the files the AI agents
page builds for you carry your address and token: the personal plugins, and
the MCP settings it shows for a client it builds no plugin for. Each plugin
archive unpacks into one folder named after it, and the install commands are
the same on macOS, Linux and Windows.

## Status legend

Each row carries four separate statuses:

- **Prepared**: the package files and instructions for this client are in this
  repository and in the release archives.
- **Verified**: install, skill discovery, update and removal were run in the
  client; the evidence is named in the row. "Not verified" says why.
- **Submitted**: sent to the catalog's review by the publisher account owner.
- **Published**: listed in the catalog.

Submission is a separate step after the materials in
[publishing/](publishing/README.md) are complete and the publisher account is
ready; a positive review decision is not guaranteed.

**OAuth sign-in (task 5)** marks a cloud client: the client's servers open the
MCP connection and accept only OAuth sign-in. Flow Steward offers it when the
installation has a public HTTPS address and an administrator has turned on cloud
AI apps (Settings → Security); you then sign in to Flow Steward and approve the
access in the window the client opens. Its skills can be installed without it.
No cloud client has been verified against a live installation yet.

Each installation's **Settings → Account → AI agents** page walks through the
rows below with the installation's own MCP address filled in, creates the
personal token where a row uses one, puts it straight into what the user
downloads or copies, and names what blocks a cloud client. The page builds its
downloads in the browser from the package files bundled with the web UI, so the
token never travels back to the server. Options a client or a role cannot use
are not shown.

**Developer** functions need a terminal and file access. They are listed only
for clients that have both. The Operator offline workflow converter also needs
a terminal, Python and file access; skill discovery alone does not establish
that a cloud client can run it.

The Developer skill `flow-steward-describe-system`, new in 1.2.0, needs file access
and Python, but no Git, Docker or Flow Steward checkout. The client checks recorded
below were made with Developer 1.0.0 and do not cover it. The Operator skill
`flow-steward-company-knowledge`, new in 1.4.0, needs only the MCP connection.
`flow-steward-load-knowledge`, also new in 1.4.0, needs a client that reads the files and
runs a program over them. It sends a large file itself with a terminal, or in ChatGPT, which
passes files to tools; in other clients the user drops the prepared file into Flow Steward.

These three skills work with company knowledge. An installation has it when its menu shows
**Company knowledge**; its MCP connection then offers the `knowledge_*` tools. Flow Steward
0.9.54 and earlier do not have it.

## Clients

### Claude Code

Terminal, IDE extensions and the desktop app's Code tab; the MCP connection is
opened from your computer. Format: Claude plugin (`.claude-plugin/plugin.json`),
installed from the `flow-steward` marketplace in `docs/agent-skills` or the
release's marketplace archive, or loaded for one session from a release zip.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | All six skills; MCP tools through the server the plugin declares | Personal token: both the personal and released plugins ask for it as the masked option `mcp_token`, kept in the system credential store. The personal archive supplies the MCP address | AI agents page: download the personal plugin (`flow-steward-operator-claude-code.zip`, a marketplace named `flow-steward-operator`), unpack it, move the folder to your home folder, then from `~` run the page's `plugin marketplace add` and install commands; the same on every system (PowerShell on Windows); or the package README with `/plugin configure flow-steward-operator@flow-steward` | The unpacked folder must stay: the client loads the plugin from it; a newer download installs only after `claude plugin marketplace remove flow-steward-operator`; older personal downloads can leave an embedded token in the client cache, so revoke that token on the AI agents page before switching to the new download; an existing manual server entry for the same installation should be removed | Yes | 1.0.0 and its three skills verified with CLI 2.1.222 (1); the 1.0.2 personal plugin installed, updated with another token and removed with CLI 2.1.222 (2) | No | No |
| Developer | All four skills; terminal and files | None | AI agents page: download `flow-steward-developer-claude-code.zip` and install it like the Operator plugin; or the [install guide](INSTALL-DEVELOPER.md) | Needs Git, Docker and a Flow Steward checkout; the unpacked folder must stay | Yes | Yes: 1.0.0 with four skills, CLI 2.1.222 in an isolated profile (1) (2) | No | No |

(1) Historical verification covered Operator 1.0.0 with three skills and
Developer 1.0.0: `claude plugin validate` on both packages and the marketplace;
marketplace add, install, `details` (skill inventory), an update exercise,
uninstall and marketplace removal; session load of both release zips. The update
exercise preceded the addition of the migration skill and does not verify the
current Operator 1.1.2 package or its four-skill inventory. For
Operator: install without options leaves the MCP server out and prints a
reminder; with options set, the server connected to a local MCP probe at the
configured address and sent the configured token as `Bearer`; the token stayed
out of the settings file, survived the update and was deleted on uninstall.
Skill listing inside a signed-in session and the interactive `/plugin
configure` dialog were not run: the isolated profile has no sign-in.

(2) On 2026-11-04 the archives the AI agents page builds were installed in an
isolated profile with exactly the page's commands, run from the home folder the
unpacked folders were moved to. Operator: `details` listed the four skills and
`claude mcp list` showed the plugin's `flow-steward` server connected to a local
Compact installation with a token the page created. After `claude plugin
marketplace remove flow-steward-operator`, the same commands installed a newer
download and the server used its token. Developer: installed beside Operator,
`details` listed its four skills. Removing both marketplaces removed both
plugins and the server; the client's plugin cache kept the Operator copy with
its token.

### Claude.ai and Cowork

Chat on the web, desktop and mobile, and Cowork tasks; plugins come from the
claude.ai account. Format: the same Claude plugin, uploaded as a release zip
(**Customize > Plugins > Upload plugin**) or, after listing, from the Anthropic
directory.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | Skills only; the plugin's MCP server entry is ignored there because its address is a user option | OAuth sign-in (task 5): Flow Steward is added as a custom connector with your address | Upload the zip; add the connector with your address | MCP tools need a public HTTPS address and cloud AI apps turned on; the offline converter requires terminal, Python and file access, which are unverified in Cowork and unavailable in chat; a connector with your own address is added by you, it is not listed in the directory | Yes | Not verified: needs a claude.ai account session | No | No |
| Developer | Not offered: chat has no terminal; Cowork file and terminal access for this package is unverified | — | — | — | — | — | — | — |

### Codex

CLI and the ChatGPT desktop app; the MCP connection is opened from your
computer. Format: a local `.agents/plugins` marketplace (the AI agents page
builds one with the client's own plugin manifest; the package README uses the
Agent Plugins `plugin.json`), or later from the OpenAI plugin directory. The IDE extension does not
support plugins, so neither package is offered there; cloud tasks are not
claimed.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | All six skills; MCP tools through the server the plugin declares | Personal token in the plugin's server file as the static header `http_headers` | AI agents page: download the personal plugin (an `.agents/plugins` marketplace named `flow-steward-operator` whose plugin manifest points at its `.mcp.json`), unpack it, move the folder to your home folder, then from `~` run the page's `plugin marketplace add` and install commands; the same on every system (PowerShell on Windows); or the package README | The commands need the client's command-line tool; the unpacked folder may be deleted after install; a newer download installs with the same commands | Yes | Not verified: with the CLI 0.166 bundled in the ChatGPT desktop app, install, skill discovery, update with another token and removal ran (3), but no MCP tool call did | No | No |
| Developer | All four skills; terminal and files | None | AI agents page: download the Developer plugin and install it like the Operator plugin; or the [install guide](INSTALL-DEVELOPER.md) | Needs Git, Docker and a Flow Steward checkout | Yes | Yes: 1.0.0 with four skills, CLI 0.166 in an isolated profile (3) | No | No |

(3) On 2026-11-04 the archives the AI agents page builds were installed with the
CLI 0.166 bundled in the ChatGPT desktop app, in an isolated profile, with
exactly the page's commands run from the home folder. Both plugins installed;
the agent listed the four Operator and four Developer skills; `mcp list` showed
the Operator plugin's `flow-steward` server with a static bearer header. Running
the same commands for a newer download replaced the token in the installed copy.
The server stayed after the unpacked folders were deleted. Removing both
plugins and marketplaces left no server and no token behind. No MCP tool was
called: the non-interactive mode refuses MCP calls that need approval. A
plugin-root Agent Plugins `plugin.json` hides the server from the client, so the
page's archive leaves it out and carries only the client's own manifest.

### ChatGPT

Chat and Work on the web, desktop and mobile; OpenAI's servers open the MCP
connection. Format: the OpenAI plugin directory listing, built from the release
zip (Agent Plugins `plugin.json` with OpenAI metadata under `extensions`).

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | Skills-only listing; MCP tools after you connect Flow Steward as a custom MCP server | OAuth sign-in (task 5) | Install from the directory; custom MCP server with your address | A listing with an MCP server needs one public address, and per-customer address templates are reserved for trusted developers, so the listing stays skills-only; an MCP server cannot be added to a skills-only listing later; the offline converter requires terminal, Python and file access and is not claimed for chat | Yes | Not verified: no publisher account or ChatGPT session | No | No |
| Developer | Skills-only listing for the desktop coding agent; not for chat, which has no terminal | None | Install from the directory | Same listing rules | Yes | Not verified: no publisher account or ChatGPT session | No | No |

### Cursor

Desktop app; the MCP connection is opened from your computer. Format: Cursor
plugin (`.cursor-plugin/plugin.json`, with `mcp.json` beside it in a personal
plugin) copied to `~/.cursor/plugins/local/`; Cursor can also read the Agent
Plugins `plugin.json`. Cloud Agents are not claimed.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | All six skills; MCP tools through the server the plugin declares | Personal token in the plugin's `mcp.json` as `Authorization: Bearer` | AI agents page: download the personal plugin (`flow-steward-operator-cursor.zip`: the plugin folder with its `mcp.json`), unpack it and move the folder into `plugins/local` inside the `.cursor` folder of your home folder, then reload the window; or the package README | The plugin folder holds the token; an organization admin may have to allow local plugin imports | Yes | Not verified: the client is not installed on the verification machine | No | No |
| Developer | All four skills; terminal and files | None | AI agents page: download the Developer plugin and install it like the Operator plugin; or the [install guide](INSTALL-DEVELOPER.md) | Needs Git, Docker and a Flow Steward checkout | Yes | Not verified: the client is not installed on the verification machine | No | No |

### Gemini CLI

Terminal; the MCP connection is opened from your computer. Google replaced
Gemini CLI with Antigravity CLI for unpaid and Google One accounts on
2026-06-18. Format: the release's `.tar.gz` archive with `gemini-extension.json`
at its root, installed from a local folder. The Gemini chat app is not claimed.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | All six skills; MCP tools from a server you add yourself | Personal token in an `Authorization` header of the server entry; Gemini CLI keeps it in its settings file | Package README for the skills; `gemini mcp add --transport http --header "Authorization: Bearer <token>" flow-steward <your address>/mcp` | The extension carries no MCP server; no gallery listing | Yes | Not verified: the client is not installed on the verification machine | — | — |
| Developer | All four skills; terminal and files | None | [Install guide](INSTALL-DEVELOPER.md) | No gallery listing | Yes | Not verified: the client is not installed on the verification machine | — | — |

### Another MCP client

Any client that is not listed above, opens an MCP connection over HTTP from
your computer and, if it can, reads skills from a folder. Format: the usual
`mcp.json` server entry and the skill folders.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | MCP tools; the skills where the client reads skill folders | Personal token in the `Authorization: Bearer` header of the server entry | AI agents page: `{"mcpServers": {"flow-steward": {"type": "http", "url": "<your address>/mcp", "headers": {"Authorization": "Bearer <token>"}}}}` filled in, and the skills archive | A client with another settings format needs the same address and header in its own form; the settings then hold the token | Yes | Not verified: depends on the client | — | — |
| Developer | All four skills; terminal and files | None | AI agents page: the Developer skills archive; or the [install guide](INSTALL-DEVELOPER.md) | Needs Git, Docker and a Flow Steward checkout | Yes | Not verified: depends on the client | — | — |

### Microsoft 365 Copilot

Copilot Chat for work accounts in Microsoft 365, Teams and Outlook; Microsoft's
servers open the MCP connection. Format: a declarative agent package (Teams app
manifest 1.30, declarative agent 1.9 with the Operator instructions and skills,
and an MCP plugin 2.4 pointing at your address) that the AI agents page builds,
or an administrator's custom connector. Built from Microsoft's documentation
(ADR 0063); nothing here has run against a Microsoft 365 tenant yet.

| Package | Functions | Auth | Setup | Limits | Prepared | Verified | Submitted | Published |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Operator | Workflow authoring, company knowledge, publishing and issue-report skills in the agent; MCP tools through the agent's plugin; reports as an MCP App inside the chat | OAuth sign-in (task 5) with a Microsoft 365 platform client a Flow Steward administrator registers (ADR 0063) | A Flow Steward administrator creates the Microsoft 365 client on the AI agents page; a Microsoft 365 administrator enters its values in the Teams Developer Portal (Tools > OAuth client registration), pastes the registration ID back, downloads the agent package and uploads it in the admin center (Agents > Upload custom agent) and makes it available; each person then signs in to Flow Steward and approves the access, which the agent's availability does not replace | Needs a public HTTPS address and cloud AI apps turned on; one package per installation, uploaded by each organisation's own administrator, so there is no store listing; the migration skill's offline converter is left out because Copilot has no terminal; agent skills are a Microsoft preview; a custom connector is not a supported path: Microsoft documents its sign-in form with a client secret and this client has none, it needs Microsoft 365 Copilot licences, and it shows no report view; whether the report view needs a CORS allowance for Microsoft's widget host is checked on the tenant (ADR 0063 decision 4); mobile is not documented by Microsoft | Yes | Not verified: needs a Microsoft 365 business tenant with admin rights | No | No |
| Developer | Not offered: Copilot Chat has no terminal or file access for this package | — | — | — | — | — | — | — |

## Catalogs and what each one indexes

A zip attached to a GitHub Release of `Flow-Steward/flow-steward-app` is an
independent install channel; it is not a catalog listing.

| Catalog | What it reads | Two listings | Status |
| --- | --- | --- | --- |
| Anthropic directory (chat, Cowork, Claude plugins) | This repository, plugin path `docs/agent-skills/flow-steward-operator` or `docs/agent-skills/flow-steward-developer`, on a tracked branch or tag | One submission per plugin folder | Materials prepared; not submitted |
| OpenAI plugin directory (ChatGPT and the desktop coding agent) | An uploaded zip: the release's `<package>-<version>.zip` | One plugin per zip | Materials prepared; not submitted |
| Cursor Marketplace | A public Git repository with `.cursor-plugin/marketplace.json` at its root | One marketplace entry per plugin folder; a separate publication repository is needed because this repository's root does not change for a catalog | Materials prepared; publication repository not created; not submitted |
| Gemini CLI extension gallery | A public repository tagged `gemini-cli-extension` with `gemini-extension.json` at its root | Would need two publication repositories | Deferred; GitHub Release archive only |

Each release archive maps to one Core commit: `release-manifest.json` in the
release records the Core repository, commit, tag and version.

## Sources

- Anthropic: [plugin manifest reference](https://code.claude.com/docs/en/plugins-reference),
  [plugin commands](https://code.claude.com/docs/en/plugins/cli-reference),
  [marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference),
  [platform support](https://claude.com/docs/plugins/platform-support),
  [submit a plugin](https://claude.com/docs/plugins/submit),
  [pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist).
- OpenAI: [build plugins](https://developers.openai.com/plugins/build/plugins),
  [plugin submission](https://developers.openai.com/plugins/deploy/submission),
  [plugins in ChatGPT](https://learn.chatgpt.com/docs/plugins),
  [MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
- Cursor: [plugins](https://cursor.com/docs/plugins),
  [plugin reference](https://cursor.com/docs/reference/plugins),
  [MCP](https://cursor.com/docs/context/mcp).
- Gemini CLI: [extension reference](https://geminicli.com/docs/extensions/reference/),
  [releasing extensions](https://geminicli.com/docs/extensions/releasing/),
  [MCP servers](https://geminicli.com/docs/tools/mcp-server/).
- [Agent Plugins schema 1.0.0](https://agent-plugins.org/schemas/1.0.0/plugin.schema.json).
- Microsoft: [MCP plugins for declarative agents](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/build-mcp-plugins),
  [MCP Apps in Copilot](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-mcp-apps),
  [OAuth for plugins](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-authentication-oauth),
  [agent skills](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/declarative-agent-skills),
  [custom federated connectors](https://learn.microsoft.com/en-us/microsoft-365/copilot/connectors/set-up-custom-federated-connectors).
