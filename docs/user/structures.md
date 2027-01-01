# Structures

A **structure** says which fields a JSON or list value must have: their names,
types, descriptions, and which of them are required. Use one when a skill
receives or returns JSON, so a missing or misnamed field is noticed at once
instead of breaking a later step.

## Two kinds

| Kind | Where you edit it | Who uses it |
| --- | --- | --- |
| Own structure | In the skill: **Registry → Skills → I/O**, on the JSON or list field | That one field |
| Shared structure | **Registry → Structures** | Every skill you link it to |

Start with an own structure. Make a shared one only when several skills must use
exactly the same fields.

## Describe the fields

1. Open the structure, or the JSON or list field of a skill.
2. Choose **Paste example JSON** and paste a correct value. The field names and
   types are taken from it. You can also add the fields by hand.
3. Correct the types, add descriptions for the model, and untick **Required** for
   a field that can have no value.
4. Save.

**Registry → Structures → New Structure** creates a shared structure the same way.
In a skill, **Use existing structure** links a shared one and **Make own copy**
turns the link into an own structure.

## What is checked

| Field | Own structure | Shared structure |
| --- | --- | --- |
| Skill output | The model is asked for it and every answer is checked | The same |
| Skill input | Checked before the model runs | Describes the input only; make an own copy to have it checked |

A field that is not required is still returned by the model, with `null` when
there is no value. In an input it may be `null` or left out.

## Where a structure is used

The **Used in** tab of a shared structure lists every skill and workflow that
links to it, with the name of the input or output. An edit applies to all of them.
A structure that is in use cannot be deleted. **Changelog** shows its earlier
versions and restores one.

## Names

Type the name of an input or output yourself. Two skills can use the same name,
such as `result`, for different data: each keeps its own description and structure.

The platform also keeps two internal lists. They have no page, because there is
nothing to set up in them:

- **Fields**: the names of all inputs and outputs, one row per name.
- **Published blocks**: the inputs and outputs of each workflow and connector that
  a step can call. The workflow builder reads them.

In the API, in MCP and in workflow bundles a shared structure is called a
`data_contract` and its address is `/api/data-contracts`. It is the same thing.
