# Install Flow Steward Developer

How to install, update and remove the
[Flow Steward Developer](flow-steward-developer/README.md) package outside a
plugin directory. The package folder, `docs/agent-skills/flow-steward-developer`
in this repository, is the plugin root: `plugin.json`
(Agent Plugins 1.0.0, also read by the OpenAI plugin directory),
`.claude-plugin/plugin.json`, `.cursor-plugin/plugin.json`, the package icon
and `skills/`. Install that directory, not only `.claude-plugin/` and not the
whole application repository. Review the files first and keep a copy of the
version you replace.

Each Flow Steward release on GitHub also carries this package as
`flow-steward-developer-<version>.zip` and `.tar.gz`, with the plugin root at
the archive root, and a marketplace archive with both packages,
`flow-steward-agent-skills-<Core version>.zip`. Check a download against the
release's `SHA256SUMS`. Which clients support which setup is listed in the
[compatibility matrix](COMPATIBILITY.md).

## Steps per client

The next example uses a local marketplace folder of your choice that holds this
directory at `plugins/flow-steward-developer`.

### Codex

Create or extend `.agents/plugins/marketplace.json` in the marketplace folder;
keep other entries:

```json
{
  "name": "flow-steward-local",
  "plugins": [{
    "name": "flow-steward-developer",
    "source": {"source": "local", "path": "./plugins/flow-steward-developer"},
    "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
    "category": "Productivity"
  }]
}
```

From the marketplace folder, check your CLI's help, then register it:

```bash
codex plugin marketplace add .
```

The CLI has no install command: in an interactive session open `/plugins`,
choose the `flow-steward-local` marketplace and install `flow-steward-developer`,
or install it from the Plugins tab of the ChatGPT desktop app. Start a new
session and find the three skills in its skills listing. To update, replace
the plugin directory, run
`codex plugin marketplace upgrade flow-steward-local`; the client runs a cached
copy, so compare the installed files with the new ones before relying on the
update, and start a new session. To remove the plugin, uninstall it in
`/plugins` or the app's Plugins tab, or run
`codex plugin marketplace remove flow-steward-local` to drop the whole local
marketplace. See [Package your plugin](https://developers.openai.com/plugins/build/plugins)
and [Plugins](https://learn.chatgpt.com/docs/plugins).

### Cursor

Copy this directory to `~/.cursor/plugins/local/flow-steward-developer`, reload
the window and find the skills under Customize. Your organization must allow
local plugin imports. Cursor reads `.cursor-plugin/plugin.json`. To update,
replace the directory and reload; to remove, delete it and reload. See
[Cursor plugins](https://cursor.com/docs/plugins).

### Claude Code

The application repository's `docs/agent-skills` folder, and the
`flow-steward-agent-skills` folder inside the release's marketplace archive,
are a ready local marketplace named `flow-steward` that lists both packages:

```bash
claude plugin marketplace add /absolute/path/to/flow-steward-agent-skills
claude plugin install flow-steward-developer@flow-steward
claude plugin details flow-steward-developer@flow-steward
```

`details` lists the three skills. In a session they appear as
`/flow-steward-developer:flow-steward-extension-authoring` and so on. For one
session without installing, start the client with
`claude --plugin-dir /absolute/path/to/flow-steward-developer`; the option also
takes the release's `flow-steward-developer-<version>.zip`.

To update, put the new release's marketplace folder in place of the old one
(each release raises `version`), run `claude plugin marketplace update flow-steward`
and `claude plugin update flow-steward-developer@flow-steward`, and
restart. To remove: `claude plugin uninstall flow-steward-developer@flow-steward`,
then `claude plugin marketplace remove flow-steward` if nothing else uses
it.

### Gemini CLI

Extract the release's `flow-steward-developer-<version>.tar.gz` into an empty
folder named `flow-steward-developer`; `gemini-extension.json` is at its root.
Then run `gemini extensions install /absolute/path/to/flow-steward-developer`,
`gemini extensions update flow-steward-developer` after replacing the folder with a
newer release, and `gemini extensions uninstall flow-steward-developer` to remove it.
Google replaced Gemini CLI with Antigravity CLI for unpaid and Google One
accounts; see [Gemini CLI extensions](https://geminicli.com/docs/extensions/reference/).

### Individual skills

You can instead copy a whole folder from `skills/` into the client's own skills
directory (`~/.agents/skills/`, `~/.cursor/skills/` or `~/.claude/skills/`, or
the project equivalents). Do not install the same skill both ways.
