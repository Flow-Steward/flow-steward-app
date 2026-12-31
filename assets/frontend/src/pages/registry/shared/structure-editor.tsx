import { Plus, X } from "lucide-react";
import { type CSSProperties, useId, useState } from "react";

import { DsAlert, DsCheckbox, DsSelect } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";

import {
  countNullableFields,
  hasChildren,
  MAX_NULLABLE_FIELDS,
  newStructureField,
  STRUCTURE_FIELD_TYPES,
  structureFromExample,
  structurePreview,
  updateField,
  type ExampleProblem,
  type StructureDraft,
  type StructureField,
  type StructureFieldType,
  type StructureItemType,
  type StructureKind,
} from "./structure-model";

type Translate = ReturnType<typeof useI18n>["t"];

/** Whether the skill receives the value or the model returns it. */
export type StructureDirection = "input" | "output";

function descriptionText(direction: StructureDirection, t: Translate): string {
  return direction === "input"
    ? t("registry.workflows.simulation.description", "Description")
    : t("react.registry.structure_field_description", "Description for the model");
}

const ROW_GRID =
  "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 md:grid-cols-[minmax(0,1.1fr)_152px_minmax(0,1.5fr)_64px_32px]";
const DEPTH_INDENT_PX = 16;

function fieldTypeLabel(type: StructureFieldType, t: Translate): string {
  switch (type) {
    case "text":
      return t("react.registry.structure_type_text", "Text");
    case "number":
      return t("react.registry.structure_type_number", "Number");
    case "integer":
      return t("react.registry.structure_type_integer", "Whole number");
    case "boolean":
      return t("react.registry.structure_type_boolean", "Yes / No");
    case "choice":
      return t("react.registry.structure_type_choice", "One of…");
    case "object":
      return t("react.registry.structure_type_object", "Object");
    case "list_text":
      return t("react.registry.structure_type_list_text", "List of text");
    case "list_number":
      return t("react.registry.structure_type_list_number", "List of numbers");
    case "list_object":
      return t("react.registry.structure_type_list_object", "List of objects");
  }
}

function exampleProblemText(problem: ExampleProblem, t: Translate): string {
  switch (problem) {
    case "invalid_json":
      return t("react.registry.structure_example_invalid", "This is not valid JSON. Check the brackets, commas and quotes.");
    case "list_for_json":
      return t("react.registry.structure_example_list_for_json", "This is a list, but the type is JSON. Paste one object, or change the type to List.");
    case "no_fields":
      return t("react.registry.structure_example_no_fields", "The example needs an object with at least one field.");
  }
}

type RowsProps = Readonly<{
  depth: number;
  direction: StructureDirection;
  fields: StructureField[];
  onAddInside: (parentId: string) => void;
  onField: (id: string, change: (field: StructureField) => StructureField | null) => void;
  readOnly: boolean;
}>;

function FieldRows({ depth, direction, fields, onAddInside, onField, readOnly }: RowsProps) {
  const { t } = useI18n();
  const fieldLabel = t("react.registry.structure_field", "Field");
  const typeLabel = t("react.registry.structure_field_type", "Field type");
  const descriptionLabel = descriptionText(direction, t);
  const requiredLabel = t("react.registry.structure_required", "Required");
  const optionsLabel = t("react.registry.structure_allowed_values", "Allowed values");
  const removeLabel = t("react.registry.structure_remove_field", "Remove field");
  return fields.map((field) => {
    const patch = (next: Partial<StructureField>) => onField(field.id, (current) => ({ ...current, ...next }));
    return (
      <fieldset aria-label={field.name || fieldLabel} className="m-0 grid min-w-0 gap-2 border-0 p-0" key={field.id}>
        {/* On a phone the whole row moves in; in the table only the name does, so the columns stay aligned. */}
        <div
          className={`${ROW_GRID} border-b border-subtle ps-[var(--structure-indent)] pb-2 md:border-b-0 md:ps-0 md:pb-0`}
          style={{ "--structure-indent": `${depth * DEPTH_INDENT_PX}px` } as CSSProperties}
        >
          <div className="min-w-0 md:ps-[var(--structure-indent)]">
            <input
              aria-label={fieldLabel}
              className="fs-input"
              disabled={readOnly}
              onChange={(event) => patch({ name: event.target.value })}
              placeholder="field_name"
              spellCheck={false}
              type="text"
              value={field.name}
            />
          </div>
          {readOnly ? <span className="md:hidden" /> : (
            <button
              aria-label={removeLabel}
              className="fs-icon-button justify-self-end md:order-last"
              onClick={() => onField(field.id, () => null)}
              title={removeLabel}
              type="button"
            >
              <X aria-hidden="true" />
            </button>
          )}
          <DsSelect
            ariaLabel={typeLabel}
            disabled={readOnly}
            onChange={(value) => {
              const type = value as StructureFieldType;
              patch({ children: hasChildren(type) ? field.children : [], type });
            }}
            options={STRUCTURE_FIELD_TYPES.map((type) => ({ label: fieldTypeLabel(type, t), value: type }))}
            value={field.type}
          />
          <div className="md:order-1 md:justify-self-center [&_.fs-checkbox-label]:!items-center [&_.fs-checkbox-mark]:!mt-0">
            <DsCheckbox checked={field.required} disabled={readOnly} onChange={(required) => patch({ required })}>
              <span className="md:sr-only">{requiredLabel}</span>
            </DsCheckbox>
          </div>
          <input
            aria-label={descriptionLabel}
            className="fs-input col-span-2 md:col-span-1"
            disabled={readOnly}
            onChange={(event) => patch({ description: event.target.value })}
            placeholder={readOnly ? "" : descriptionLabel}
            type="text"
            value={field.description}
          />
        </div>
        {field.type === "choice" ? (
          <label
            className="flex flex-wrap items-center gap-2"
            style={{ paddingInlineStart: (depth + 1) * DEPTH_INDENT_PX }}
          >
            <span className="fs-field-helper">{optionsLabel}</span>
            <input
              className="fs-input min-w-40 flex-1"
              disabled={readOnly}
              onChange={(event) => patch({ options: event.target.value })}
              placeholder={t("react.registry.structure_allowed_values_example", "first, second, third")}
              type="text"
              value={field.options}
            />
          </label>
        ) : null}
        {hasChildren(field.type) ? (
          <>
            <FieldRows depth={depth + 1} direction={direction} fields={field.children} onAddInside={onAddInside} onField={onField} readOnly={readOnly} />
            {readOnly ? null : (
              <div style={{ paddingInlineStart: (depth + 1) * DEPTH_INDENT_PX }}>
                <button className="fs-button ghost sm" onClick={() => onAddInside(field.id)} type="button">
                  <Plus aria-hidden="true" />
                  {t("react.registry.structure_add_inside", "Add field inside {name}", {
                    name: field.name || t("react.registry.structure_this_object", "this object"),
                  })}
                </button>
              </div>
            )}
          </>
        ) : null}
      </fieldset>
    );
  });
}

/** The fields of a JSON or list value, next to what the whole value looks like. */
export function StructureTable({
  direction = "output",
  draft,
  kind,
  onChange,
  readOnly = false,
}: Readonly<{
  direction?: StructureDirection;
  draft: StructureDraft;
  kind: StructureKind;
  onChange?: (draft: StructureDraft) => void;
  readOnly?: boolean;
}>) {
  const { t } = useI18n();
  const locked = readOnly || !onChange;
  // Any edit makes the rows the truth; the stored schema no longer describes them.
  const change = (next: Partial<StructureDraft>) => onChange?.({ ...draft, ...next, schema: null });
  const nullable = countNullableFields(draft.fields);

  if (!draft.editable) {
    return (
      <div className="grid gap-3">
        <p className="fs-field-helper">
          {t("react.registry.structure_schema_only", "This structure has rules the table cannot show, so it is shown as JSON Schema. It works and is saved as it is.")}
        </p>
        <pre className="fs-log-output">{structurePreview(draft, kind)}</pre>
      </div>
    );
  }

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px] xl:items-start">
      <div className="grid min-w-0 gap-2">
        {kind === "list" ? (
          <div className="fs-field max-w-64">
            <span className="fs-field-label">{t("react.registry.structure_list_item", "One list item is")}</span>
            <DsSelect
              ariaLabel={t("react.registry.structure_list_item", "One list item is")}
              disabled={locked}
              onChange={(value) => {
                const itemType = value as StructureItemType;
                change({ fields: itemType === "object" ? draft.fields : [], itemType });
              }}
              options={[
                { label: t("react.registry.structure_item_object", "Object with fields"), value: "object" },
                { label: fieldTypeLabel("text", t), value: "text" },
                { label: fieldTypeLabel("number", t), value: "number" },
              ]}
              value={draft.itemType}
            />
          </div>
        ) : null}
        {draft.itemType === "object" ? (
          <>
            <div aria-hidden="true" className={`${ROW_GRID} fs-field-helper hidden md:grid`}>
              <span>{t("react.registry.structure_field", "Field")}</span>
              <span>{t("trash.columns.type", "Type")}</span>
              <span>{descriptionText(direction, t)}</span>
              <span>{t("react.registry.structure_required", "Required")}</span>
              <span />
            </div>
            <FieldRows
              depth={0}
              direction={direction}
              fields={draft.fields}
              onAddInside={(parentId) => change({
                fields: updateField(draft.fields, parentId, (field) => ({
                  ...field,
                  children: [...field.children, newStructureField()],
                })),
              })}
              onField={(id, update) => change({ fields: updateField(draft.fields, id, update) })}
              readOnly={locked}
            />
            {locked ? null : (
              <div>
                <button className="fs-button" onClick={() => change({ fields: [...draft.fields, newStructureField()] })} type="button">
                  <Plus aria-hidden="true" />
                  {t("react.registry.structure_add_field", "Add field")}
                </button>
              </div>
            )}
            {nullable ? (
              <p className="fs-field-helper">
                {direction === "input"
                  ? t("react.registry.structure_input_optional_help", "A field that is not required may be null or left out.")
                  : t("react.registry.structure_nullable_help", "A field that is not required is still returned, with null when there is no value.")}
              </p>
            ) : null}
            {direction === "output" && nullable > MAX_NULLABLE_FIELDS ? (
              <DsAlert title={t("react.registry.structure_too_many_nullable", "Too many fields that are not required")} tone="warning">
                {t("react.registry.structure_too_many_nullable_help", "Claude models accept at most {limit}. This structure has {count}.", { count: nullable, limit: MAX_NULLABLE_FIELDS })}
              </DsAlert>
            ) : null}
          </>
        ) : null}
      </div>
      <div className="grid min-w-0 gap-2">
        <span className="fs-field-helper">
          {direction === "input"
            ? t("react.registry.structure_input_preview", "The skill expects")
            : t("react.registry.structure_preview", "The model must return")}
        </span>
        <pre className="fs-log-output">{structurePreview(draft, kind)}</pre>
      </div>
    </div>
  );
}

/** Builds the fields from a pasted example of a correct value. */
export function StructureExampleForm({
  direction = "output",
  kind,
  onCancel,
  onCreate,
  replaces,
}: Readonly<{
  direction?: StructureDirection;
  kind: StructureKind;
  onCancel: () => void;
  onCreate: (draft: StructureDraft) => void;
  /** Whether fields are already there and would be replaced. */
  replaces: boolean;
}>) {
  const { t } = useI18n();
  const id = useId();
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<ExampleProblem | null>(null);
  return (
    <div className="grid gap-3">
      <div className="fs-field">
        <label className="fs-field-label" htmlFor={id}>
          {direction === "input"
            ? t("react.registry.structure_input_example", "Example of a correct input")
            : t("react.registry.structure_example", "Example of a correct answer")}
        </label>
        <textarea
          aria-describedby={`${id}-help`}
          aria-invalid={problem ? true : undefined}
          className="fs-textarea fs-code-value min-h-48"
          id={id}
          onChange={(event) => {
            setText(event.target.value);
            setProblem(null);
          }}
          placeholder={kind === "list" ? '[\n  { "description": "Office chair", "quantity": 2 }\n]' : '{\n  "supplier": "ACME",\n  "total": 241.5\n}'}
          spellCheck={false}
          value={text}
        />
        <span className="fs-field-helper" id={`${id}-help`}>
          {replaces ? `${t("react.registry.structure_example_replaces", "This replaces the current fields.")} ` : ""}
          {t("react.registry.structure_example_help", "Field names and types are taken from the example. You can correct them afterwards.")}
        </span>
      </div>
      {problem ? <DsAlert title={exampleProblemText(problem, t)} tone="danger" /> : null}
      <div className="flex flex-wrap gap-2">
        <button
          className="fs-button primary"
          onClick={() => {
            const result = structureFromExample(text, kind);
            if ("problem" in result) {
              setProblem(result.problem);
            } else {
              onCreate(result.draft);
            }
          }}
          type="button"
        >
          {t("react.registry.structure_create_fields", "Create fields")}
        </button>
        <button className="fs-button" onClick={onCancel} type="button">
          {t("extensions.repeater.cancel", "Cancel")}
        </button>
      </div>
    </div>
  );
}
