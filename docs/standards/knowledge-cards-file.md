# File of prepared knowledge cards

The one format in which many cards arrive in a knowledge base at once (ADR 0086 §6). The
user's own assistant reads the original, whether it is a spreadsheet, a PDF or a scan, and a
program it runs writes this file. Core reads no spreadsheets and maps no columns.

The result is always a draft. A person checks it and publishes the whole file, or nothing.
The file itself is not kept; the original document is stored separately and the cards name it.

## The file

- UTF-8 text, with any name. At most 10,000 cards and 50 MB.
- One card in each line, as one JSON object. Empty lines are skipped.
- The first line may describe the file. Then it is an object with the one key `file`,
  and everything about the file is inside it.

```jsonl
{"file": {"type": "Product", "key": ["code"], "exported_on": "2027-01-31"}}
{"title": "Core drill 52 mm", "description": "For concrete.", "fields": {"code": "00071", "price": 48.5}}
{"title": "Core drill 68 mm", "description": "For concrete.", "fields": {"code": "00072", "price": 61}}
```

## A card

The same fields as in `knowledge_save_draft`: `title`, `description`, `entity_type`, `fields`,
`categories`, `tags`, `sources`, `relations`, `workflows`, `review_by`, `valid_from`,
`valid_to`, `card_key`, `card_id`. Nothing else is accepted, so that a misspelt name is an
error and not a lost value.

- Values are written as the type asks: a number without a currency or a thousands separator, a
  date as `2027-01-31`, yes or no as `true` or `false`. A code such as an article number is a
  text in quotes. `"00071"` and `"71"` are two different codes.
- A field the original says nothing about is left out. In a card that exists already, every
  part that is left out, such as `tags` or one of the `fields`, stays as it is, and one sent
  empty (`null`, `""` or `[]`) is emptied. A list is replaced as a whole.
- `sources` names the stored original by its `file_id`, with the `page`, `sheet` or `row`.
- `relations` may name other cards of the file by the `card_key` those lines have.
- `line` is only for corrections, see below.

## What the first line may say

| Name | Meaning |
| --- | --- |
| `type` | The type of every card whose line has no `entity_type`. |
| `key` | The fields a card is found by, together: `["supplier", "code"]`. Without it, the fields the type marks as its key; without those, every line has a `card_key`. |
| `exported_on` | The day the data is from. |
| `leave_out` | Numbers of lines with errors to give up, when a draft is continued. |
| `proposals` | The same as in `knowledge_save_draft`: new kinds of links and new types. |

## Which card a line is about

1. The one its `card_id` names.
2. Otherwise the one with the same values in all key fields. A line whose key is incomplete, or
   fits more than one card, is an error. Two lines about one card are both errors.
3. Otherwise, without key fields, the one with its `card_key`.

A line that fits no card makes a new one. Without a `card_key` of its own, its key is made of
the values it is found by.

## The answer

How many cards of the draft are new and changed, how many lines say what is published already,
and the errors by line number. A line number is the place in the file as it was sent.

- Good lines are in the draft. Lines with errors are kept beside it with their numbers and
  reasons, and the draft cannot be published until each is corrected or left out.
- To correct, send a second file for the same draft with those lines only, each with `"line"`
  and its number, and say which revision of the draft they were corrected for. When somebody
  changed the draft since, nothing is taken. Lines without a number are new ones.
- A line that says what the card says already does not enter the draft.
- Published cards of the same types that no line names are counted as missing. They are not
  changed or deleted.
- When a card was published later than `exported_on`, a person has to confirm in the interface
  that the file is right.
- The same file sent again finds the draft it made.

## How it is handed over

| Who | How |
| --- | --- |
| An assistant with a terminal | `knowledge_upload_link` gives an address for one file, for ten minutes: `curl -T cards.jsonl 'ADDRESS'`. |
| ChatGPT | `knowledge_load_file` takes the file of the conversation. |
| A person | Drops the file into “Load a file” of the knowledge base. |

Few cards need no file: `knowledge_save_draft` takes them directly.
