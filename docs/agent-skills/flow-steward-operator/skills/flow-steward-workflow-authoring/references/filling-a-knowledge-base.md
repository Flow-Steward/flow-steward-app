# Keep a Knowledge Base the Same as Another System

A scheduled workflow reads a database, a price list or a folder and keeps cards for its
records. An unchanged record costs no model call. A record that is gone takes its card out
of the base. To load a file once, use the `flow-steward-load-knowledge` skill instead.

## 1. Ask before you build

1. Where the records are, and which column names a record for good: an id or a code, never
   a name.
2. Whether the source is the full list. From a full list a missing record unpublishes its
   card (`full_list: true`); an addition, such as today's delivery notes, leaves the other
   cards alone (`false`). When the user cannot say, ask with an example: "If a hotel is not
   in the table any more, should its card disappear?"
3. Which type the cards get, and which column goes to which field. Read the type with
   `capability_describe`. When the base has none that fits, an administrator adds it first.
4. Whether the columns already have a title and a readable text. Then no model is needed;
   say so, it is the better way for a large catalogue.

Tell the user, before you save:

- Everybody who may read the base can read these cards, and for most bases that is every
  employee. Purchase prices, margins and personal data of customers do not belong there: leave
  such columns out of the query. What only some people may see needs a base of its own that an
  administrator limits to them.
- Stock, free places and sums that change all the time do not belong in cards. A workflow
  reads them from the database when they are asked for
  ([dataset-queries.md](dataset-queries.md)).

## 2. The steps

```text
schedule → dataset_query → compare → For each record to write: agent, collect
         → save_draft → publish
```

1. `dataset_query` with a saved, approved query that returns only the columns the cards
   need. Name no column that differs in every run, such as an export time: every record
   would count as changed. Set `row_limit` above the number of records: a step that reaches it
   stops. The highest `row_limit` is 1,000 by default, so 999 records fit in one read; for
   more see "A long source" below.
2. `set_variable`: `state.texts: {}`.
3. `knowledge_base` `compare`: `records: state.hotels` (the whole result of the query, not
   only its rows, so that a cut answer is noticed), `sync_set: hotels`, `record_key: id`,
   `full_list: true`, `result_target: state.changes`.
4. For each over `state.changes.to_write`, `item_name: item`:
   - an agent that gets `state.item.record` and returns `{title, description}`, nothing else;
   - `collect` with `target: state.texts`, `source` its answer, `mode: set_key`,
     `key: {source: state.item.key}`.
   An error of the agent may go on to the next item: a record without a text is tried again
   in the next run.
5. `save_draft`: `comparison: state.changes`, `texts: state.texts`, `entity_type`, and
   `card` with the column of the title and of every field. Values never go through the
   model. When the columns have the text too, name them in `card` and leave out steps 2 and 4
   and `texts`.
6. `publish`: `draft: state.saved_draft`. With nothing to do it does nothing, so no
   condition is needed.

Tell the agent: write only from the record it was given; a value that is empty is not
known, so do not mention it and do not guess it; write the words an employee would search
for; no prices or dates in the text, they are in the fields.

## 3. The first load

1. Before anything is written, find out how many records go to the model: test the workflow
   up to `compare`, or count with the query. Tell the user the number, since every record is one
   model call, and wait for a yes when it is large.
2. Leave out `publish` at first. The draft waits under Company knowledge, an
   administrator reads the cards and publishes them. A later run adds to the same draft.
3. Then add `publish` and the schedule. No tool creates a schedule: an administrator sets
   it on the **Schedules** tab.

## What the run does by itself

- A failed, empty or cut answer stops the run and unpublishes nothing.
- When more than a fifth of the cards would go at once, `publish` returns `status: held` and
  the draft waits under **Company knowledge** for an administrator. Nobody gets a message by
  itself: when the user wants one, add an `if` with `state.published.status == held` and a step
  that sends it.
- Only cards this workflow made are unpublished. A card that people or another workflow made
  is not taken away. Two workflows cannot fill the same card: change the workflow you have
  instead of adding a second one. Once the first is deleted, another may take its cards over.
- For a source that gives everything that differs from the published cards, such as the changes since
  the published release, add `replace_waiting: true` to `compare` with `full_list: false`: what waits in
  the draft and is not among the records was taken back and leaves it. For events that may come late
  add `as_of`, the date and time of the source: `state.changes.late` is then true, and nothing is saved.
  Give `source_version` with it, the name of that state: the full hash of the commit, looked up in the
  source and never a tag. When another state with the same time was handled before,
  `state.changes.conflict` is true, `save_draft` returns the status `conflict`, and nothing is saved.
  Add a condition for it, after `compare` and after `save_draft`, that tells a person which one was
  handled (`handled_version`), which one was not, and that it can be run again with a later time.
  Pass the comparison to `save_draft` in every run, also when nothing changed: only then is that time
  remembered, and an older event cannot bring a change back. Its `taken_back` names what left the draft.
  Send the time with its time zone: a time more than an hour in the future is refused.
- A category or a tag that the taxonomies of the base do not have is left out, the card keeps
  what it had, and `save_draft` names it in `unknown_labels`. Tell the user to add it in the base
  or to change its name in the source.
- What people add, such as tags and links, stays. A corrected text is replaced when its
  record changes: correct the source instead.
- To write every card again, for example after you changed the agent, add a constant to the
  query, such as `2 AS text_version`, and raise it.

## A long source

Read a source of 1,000 records or more in parts, ordered by its key. A draft holds a limited
number of cards; `save_draft` says when it is full.

1. Start with `state.changes: {seen: []}` and `state.after: 0`.
2. The query takes `after` and ends with `WHERE id > :after ORDER BY id LIMIT 500`; the
   step's `row_limit` is larger, for example 501. A preview shows at most 100 rows of it.
3. `compare` with `full_list: false` and `seen: state.changes.seen`; then the For each and
   `save_draft` as above, and `publish` when the parts together do not fit into one draft.
4. `set_variable`: `state.after: {source: state.hotels.rows.499.id}`. It is empty when the
   part was not full. Then an `if` with `state.after != null`; its `true` edge goes back to
   the query with `rework: true`. A run has 50 such returns.
5. After the last part: `compare` with `records: []`, `seen: state.changes.seen` and
   `full_list: true`, then `save_draft` and `publish`.

## Files that arrive in a folder

"Every morning take the price lists from this folder." Ask three things: which folder, which
card type, and what one file means: the **full list** (a price list: what is not in it any
more is unpublished) or an **addition** (delivery notes of the day: nothing is unpublished).

The server cannot see a folder on somebody's computer. Suggest to synchronise it with Google
Drive, OneDrive or Dropbox. Otherwise the user's own assistant can load the files, with the
`flow-steward-load-knowledge` skill, while the computer is on.

Look for the source with `capability_search`. All of them list a folder and fetch a file:

| Source | List | Record key |
| --- | --- | --- |
| FTP, SFTP, S3, Dropbox (File Transfer) | `list_files`, `limit: 500`: `files` with `name`, `size_bytes`, `modified_at` | `name` |
| OneDrive, SharePoint (Microsoft 365) | `list_drive_items`: `items`, in pages | the item's id |
| Google Drive (Google Workspace) | `search_drive_files`: `files`, in pages | `file_id` |

A Google Drive connection sees only files that were opened or created through it. Test the
list on the user's folder before you promise anything.

```text
schedule → list folder → wait 1 minute → list folder again → compare the files
  → For each new or changed file: fetch → read rows → compare the rows → save_draft → publish
  → stop_fail when a file failed, else stop_success
```

1. Compare the files: `records: state.folder.files`, `earlier: state.first_look.files`,
   `sync_set: files`, `record_key: name`, `full_list: false`. An unchanged file is not
   fetched, a file somebody still writes waits for the next run, and a file that left the
   folder unpublishes nothing. Files stay where they are.
2. For each over `state.new_files.to_write`, `item_name: file`. Inside it:
   - **Excel, CSV:** `tabular_feed` `read` with `options: {format: xlsx}` or `csv`, since a
     fetched file has no name of its own, then `read_rows`. No model. `read_rows` gives at most
     1,000 rows. A longer file is read in parts as above: `offset: state.offset` in `read_rows`,
     then `state.offset` from `state.rows.next_offset`, which is empty after the last part. Give
     `completes` to every `save_draft` of the file: it counts as read with the last one, that of
     the comparison with `full_list: true`.
   - **PDF, scan:** a document extension gives the text, then an agent returns a list of
     records with the fields of the type and a unique code. Tell it to copy values and to
     leave out what it cannot read. Keep these cards as a draft until an administrator has
     checked some.
3. `compare` the rows: `sync_set: "prices in {{ state.file.key }}"`, `full_list` as the user
   said. A new file with the same codes, as `prices-03.xlsx` after `prices-02.xlsx`, continues
   the cards once the old file is gone from the folder; while both are there, it fails, since
   two lists would change the same cards in turn. Cards of rows that the new file does not name
   stay published. When they should disappear, use one name for all files: `sync_set: prices`.
4. `save_draft` with `comparison`, `card`, and
   - `completes: state.file`: the file counts as read once its cards are published;
   - `original: {file: <the fetched artifact>, name: "{{ state.file.record.name }}"}` with
     `first_row: 2` for a table with one heading row, or `page` naming the column with the
     page. When an Excel file may have empty rows, or is read in parts, leave `first_row` out
     and read it with `options: {format: xlsx, row_numbers: true}`: every row then brings its
     number. The file is stored with its cards; the same name is its next version.
5. Give every step in the For each `error_policy: {on_error: route_to_step}` and send its
   `error` outcome to a `collect` that appends `state.file.key` to `state.failed`, and from
   there to the end of the item. The other files go on, and the next run takes the failed one
   again. Start the workflow with `state.failed: []`. After the For each, an `if` with
   `state.failed.0 != null` leads to `stop_fail`, so that somebody sees it. Its message is a
   fixed text, it fills in no values: the run shows which files failed and why.

The list stops the run when it is cut or has a next page: more than 500 files are never
read in part without a word. Ask the user to split the folder, or read page by page with `seen`.
A list with folders in it needs a `continue` for them.
