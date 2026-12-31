## Flow Steward, the next version

> **Not released.** These are the notes of a branch in development, made from Flow Steward 0.9.54.
> The version is not decided yet. When it is, this file becomes `<version>.md`.

### Company knowledge

- Keep what your company knows in knowledge bases: services, prices, rules and terms as short cards that people and assistants find by words, by meaning and through links between cards. An administrator publishes; an operator or an assistant prepares a draft. One list shows every card as Draft, Changed or Published; tick the waiting ones to publish or discard them.
- Give cards their own types and fields, such as a price or a colour, and filter and sort by them.
- Link cards with kinds of relation you name yourself, and ask for everything that belongs to a card, for example every product of a supplier.
- Keep a large catalogue beside the company's rules: search answers quickly in a base of 100,000 cards, and the goods do not push the rules out of the first results. Categories are shown as a tree with the number of cards.
- Limit a base to operators or to administrators. Reports of a wrong card and questions that found no answer come to one page.
- Choose the provider for search by meaning in **Settings → Chat Models**. Without one, search works by words and links.
- A deleted base or card goes to **Trash**, like everything else. An administrator restores it with its history and documents or erases it for good.
- Export a base to CSV or Markdown.

### Knowledge on your website

- Under **Company knowledge**, **Websites** an administrator creates a key for the company's website or app and chooses the bases it opens. The website finds cards by the meaning of a visitor's question and shows what is linked to them.
- The key only reads published cards of bases that all employees can read. It works from the website's server and not from a page, what visitors ask is not stored, and deleting the key stops it at once.

### Loading files

- Give a price list, contracts or scans to your own ChatGPT or Claude: it prepares the cards, and up to 10,000 of them arrive as one draft. You see what is new, changed and missing, and the lines with errors. The cards appear in the list of the base, and you publish all of them or only those you tick.
- **Load a file** in a knowledge base takes the prepared file when the assistant cannot send it itself.
- An assistant can propose a card type the base lacks. An administrator adds it, or picks an existing one, together with the draft.

### Original documents

- Store the document a card was made from. The card names its version and the page, sheet or row, and a PDF opens at that page.
- Add a newer version: cards made from an earlier one are marked and do not change by themselves. A document can be limited to administrators.
- A document is stored once, however many cards use it, and is removed together with the last card revision that needs it.

### Knowledge from extensions

- An extension can bring a knowledge base that its publisher keeps up to date, for example about the system it connects. Every card says where it is from, when it was checked and what it is right for. Nobody changes it here; your own additions go into a base of the company, and a search shows both.
- After installation only administrators read such a base, and workflows do not use it until an administrator allows it. An update replaces its cards; if it fails, the previous version stays. Before an extension is uninstalled you see which workflows use its base.
- An extension can also offer a structure, card types and categories, for a new base of your own.
- A package may now hold only such content, without a program.

### Knowledge in workflows

- The new **Knowledge base** step searches, reads and lists cards, and saves and publishes drafts, for example from a price list, and keeps that file as the original of its cards. An administrator allows each base to be read or updated by workflows; both are off at first. A Test Run writes nothing.
- A scheduled workflow can keep a base the same as a database. The step's new **Compare** action finds new, changed and missing records, so a model describes only what changed and an unchanged record costs nothing. Prices and other values are copied without a model. The card of a missing record is unpublished and comes back with its record. A failed, empty or cut answer unpublishes nothing, and when more than a fifth of the cards would go at once, an administrator decides.
- The same action follows a folder. When a file changes, only its cards are updated, the file is kept as their original, and one unreadable file does not stop the others. A file that replaces one that is gone from the folder, such as the list of the next month, continues its cards.
- **Save Links** links cards by what your data shows, such as which screw is mostly used with a board or what is bought together. A saved query counts the pairs, the step replaces the links of its last run, and a card shows them with the number of cases and the time. They do not change what search finds. An assistant can also send links it counted, for example from an Excel file; they wait until an administrator confirms them.
- A text you correct in the waiting draft stays as you wrote it, also when a later run adds to the same draft.
- A workflow can work with a base that not all employees can read, for example to calculate an offer from a purchase price. Only administrators see such a run in full. Everyone else sees its status, its result and the fields of a review, everywhere: on pages, in live updates, reports, search, notifications and through assistants.

### System descriptions

- Import the description of a CRM, shop or other system as a folder of text files that follows one standard, check what is new, changed or missing, and publish it as a whole. The new `flow-steward-describe-system` skill of the Developer package writes such a folder from code, database structure, documents or an API.
- Ask the same skill to bring a description up to date. It reads what changed in Git between the version it studied and the one in production, reads only the cards this touches again, and says why each one changed. It also goes through the other places the description lists: documentation, an API specification, a snapshot of the structure.
- Describe several connected systems, each in a base of its own. The card of a system says what it exchanges with which other system, by which fields the records match and which system is right. An assistant that builds a workflow follows this to the second system. The inputs and results of an operation are tables.
- A workflow can keep a waiting draft equal to its source: a change that was taken back leaves the draft, and a run that comes late does not replace a newer state, also when the newer one had changed nothing. Two commits with exactly the same time are not mixed: the first one stays, and the run says which one was not prepared and what to do. What a person corrected stays.

### Saved dataset queries

- Saved queries have versions. A report keeps running the version it was made with until you choose a newer one.
- An assistant can check, try and save a query. An administrator tries it and approves it in the browser.
- A step that names a version stops when the result reaches its row limit, so an incomplete table is never reported as complete.
- Query parameters can read the result of an earlier step.

### Assistants (MCP)

- New tools read, search and draft knowledge, open and store original documents, and work with saved queries. `search` and `fetch` follow the format ChatGPT expects for company knowledge.
- The Operator plugin has a new skill, `flow-steward-company-knowledge`: answers with links to the cards, lists, drafts and corrections. Another new skill, `flow-steward-load-knowledge`, loads files with your agreement after a trial of a few rows. Its workflow skill now covers saved queries and reports made from them.
- An assistant takes figures only from the result a workflow declares, never from the steps on the way, which may differ from it. A workflow people ask about returns its final rows beside the report; the authoring guide has a whole example. With the report alone, the assistant gives its link and says that it does not have the exact figures.
- An argument that a tool does not have is refused by name, for every tool. It used to be ignored, so a search with a misspelled filter answered from everything.
- The project's workflow list includes descriptions, so assistants can tell similar reports apart.

### Fixes

- A workflow that reads an Excel file with dates no longer stops. A date arrives as text, such as `2027-01-31`.
- A damaged Excel file is an error of its step, which a workflow can handle, and no longer ends the whole run.
- An agent output declared as an object is now an object for the next step with OpenAI's models too. It could arrive as text, and a condition on one of its fields then never matched.
- An operator sees a report with all its tables on the page of a run and in a review, instead of its summary only. The report comes first, and data that is returned beside it for assistants is folded under it.
- A result field hidden under **For operators** is no longer sent to operators and viewers in any way: result, lists and filters, reviews, files, live updates, notifications and assistants. It used to be hidden on the page only. They no longer open the messages, logs and steps of such a run, which hold the same value. An operator who approves a review keeps the hidden value as it is.
- The list of runs in an operator's section shows by itself when a run has ended.
- A step that follows the **On error** connection of another step and takes its `errors` is no longer reported as having an input nobody produces.

### Upgrade

- Access tokens with `read:*` can now read knowledge, and those with `command:*` can also prepare drafts, always within the rights of their user. Replace a token whose holder should not have this.
- Reconnect assistants that use **Monitor and run workflows**: existing connections do not receive the new permissions.
- Update installed agent plugins to Operator 1.4.6 and Developer 1.2.0. Download the plugin again on **Settings → Account → AI agents**, replace the unpacked folder and follow the steps on that page. In Claude Code, first run `claude plugin marketplace remove flow-steward-operator`. The older plugin keeps working, but does not know about company knowledge.
- A query preview through an access token no longer returns rows. An administrator can allow sample rows for a dataset, in the browser.
- A workflow whose saved query is missing or in the trash can no longer be enabled or saved as enabled. One that is enabled already still runs, and only the step with that query fails, as before.
- Existing query steps keep running the version they had before the upgrade.
- `flow-steward backup` saves the database, not stored files. For production, keep files in external S3-compatible storage with object versions turned on. For bundled storage, set up the copy described in the guide under **Backing up stored files**.
