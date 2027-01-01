import { useI18n } from "@/lib/i18n/useI18n";
/* eslint-disable react-refresh/only-export-components */
import { DsCheckbox, DsSelect } from "@/components/shared/design-system";
import { firstStringFromUnknownValue, isTruthy } from "@/lib/utils/unknown-values";
import type { StructureDirection } from "@/pages/registry/shared/structure-editor";
import type { JsonSchema, StructureDraft } from "@/pages/registry/shared/structure-model";

import { structureForType, structureKindOf } from "./contract-items";
import { IoStructure } from "./io-structure";

export type ContractDraftItem = {
  contract_id: string;
  description: string;
  /** Keeps a row's inputs and panels attached to it while rows are added and removed. */
  draftKey?: string;
  /** The schema of the shared structure the row links to, for reading only. */
  linkedSchema?: JsonSchema | null;
  name: string;
  required: boolean;
  /** The field's own structure as it is stored. */
  schema?: JsonSchema | null;
  /** The field's own structure once it is edited here. */
  structure?: StructureDraft;
  type: string;
};

export type DataContractOption = {
  enabled?: boolean;
  id: string;
  kind?: string;
  label: string;
  schema?: JsonSchema | null;
  skillCount?: number;
};

const CONTRACT_VALUE_TYPES = ["text", "json", "list", "number", "boolean"] as const;
const CONTRACT_VALUE_TYPE_LABEL_KEYS = {
  text: "react.registry.text",
  json: "react.registry.contract_type_json",
  list: "react.workflows.list",
  number: "react.workflows.number",
  boolean: "react.workflows.boolean",
} as const;

/**
 * The published inset surface plus layout utilities only. Column spans are the
 * overlap guard for the row, and a test pins two of them.
 */
const CONTRACT_EDITOR_ROW_CLASS =
  "fs-surface-radius fs-surface-inset border border-subtle grid gap-3 p-3 md:grid-cols-12 md:items-start";

let nextDraftKey = 0;

export function emptyContractDraftItem(required: boolean): ContractDraftItem {
  nextDraftKey += 1;
  return {
    contract_id: "",
    description: "",
    draftKey: `new-${nextDraftKey}`,
    name: "",
    required,
    type: "text",
  };
}

function schemaFromUnknown(value: unknown): JsonSchema | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as JsonSchema) : null;
}

function normalizeContractDraftItem(
  row: Record<string, unknown>,
  requiredByDefault: boolean,
  index: number,
): ContractDraftItem {
  return {
    contract_id: firstStringFromUnknownValue([row.contract_id, row.data_contract_id, ""]).trim(),
    description: firstStringFromUnknownValue([row.description, row.notes, ""]).trim(),
    draftKey: `stored-${index}`,
    linkedSchema: schemaFromUnknown(row.contract_schema),
    name: firstStringFromUnknownValue([row.name, row.output, row.field, ""]).trim(),
    required:
      typeof row.required === "boolean" ? row.required : requiredByDefault,
    schema: schemaFromUnknown(row.schema),
    type: firstStringFromUnknownValue([row.type, row.kind, row.value_type, "text"]).trim() || "text",
  };
}

export function normalizeContractDraftItems(
  rows: Array<Record<string, unknown>>,
  requiredByDefault: boolean,
): ContractDraftItem[] {
  return rows.map((row, index) => normalizeContractDraftItem(row, requiredByDefault, index));
}

export function normalizeDataContractOptions(rows: Array<Record<string, unknown>>): DataContractOption[] {
  return rows
    .map((row) => {
      const id = firstStringFromUnknownValue([row.contract_id, row.id, ""]).trim();
      if (!id) {
        return null;
      }
      return {
        enabled: row.enabled !== false,
        id,
        kind: firstStringFromUnknownValue([row.kind, ""]).trim(),
        label: firstStringFromUnknownValue([row.display_name, id]).trim() || id,
        schema: schemaFromUnknown(row.schema_json),
        skillCount: typeof row.skill_count === "number" ? row.skill_count : 0,
      };
    })
    .filter(isTruthy);
}

/**
 * A save result is either a confirmation or an error, and those are different
 * roles rather than two colours of the same one.
 */
function statusClass(status: string) {
  return /^saved/i.test(status) ? "fs-field-helper" : "fs-ink-danger";
}

function editorHelp(structureOf: StructureDirection | undefined, t: ReturnType<typeof useI18n>["t"]): string {
  switch (structureOf) {
    case "input":
      return t("react.registry.structure_inputs_help", "What this skill needs to start. For JSON and lists, describe the fields, and the input is checked against them before the model runs.");
    case "output":
      return t("react.registry.structure_outputs_help", "What this skill must return. For JSON and lists, describe the fields, and every answer is checked against them.");
    default:
      return t("react.registry.agent_own_io_help", "What this agent itself takes and returns, besides the inputs and outputs of its skills and tools.");
  }
}

export function ContractEditorCard({
  addLabel,
  contractOptions,
  emptyMessage,
  items,
  onAdd,
  onChange,
  onRemove,
  onSave,
  requiredByDefault,
  saveLabel,
  saveStatus,
  saving,
  structureOf,
  title,
}: Readonly<{
  addLabel: string;
  contractOptions: DataContractOption[];
  emptyMessage: string;
  items: ContractDraftItem[];
  onAdd: () => void;
  onChange: (index: number, next: Partial<ContractDraftItem>) => void;
  onRemove: (index: number) => void;
  onSave: () => void;
  requiredByDefault: boolean;
  saveLabel: string;
  saveStatus: string;
  saving: boolean;
  /** Whose JSON and list fields describe their structure; an agent's own fields store none. */
  structureOf?: StructureDirection;
  title: string;
}>) {
  const { t } = useI18n();
  return (
    <div className="fs-panel-group">
      <div className="fs-panel-heading">
        <div>
          <h2 className="fs-panel-title">{title}</h2>
          <p>{editorHelp(structureOf, t)}</p>
        </div>
        <button className="fs-button" onClick={onAdd} type="button">
          {addLabel}
        </button>
      </div>
      {items.map((item, index) => (
        <div className={CONTRACT_EDITOR_ROW_CLASS} key={item.draftKey || `${title}:${index}`}>
          {(() => {
            const structuredType = Boolean(structureKindOf(item.type));

            return (
              <>
                <div className="fs-field md:col-span-9">
                  <label className="fs-field-label" htmlFor={`${title}-name-${index}`}>
                    {t("settings.mcp.fields.name", "Name")}</label>
                  <input
                    className="fs-input"
                    id={`${title}-name-${index}`}
                    onChange={(event) => onChange(index, { name: event.target.value })}
                    placeholder={t("settings.mcp.fields.name", "Name")}
                    type="text"
                    value={item.name}
                  />
                </div>
                <div className="fs-field md:col-span-3">
                  <span className="fs-field-label">{t("trash.columns.type", "Type")}</span>
                  <DsSelect
                    ariaLabel={t("trash.columns.type", "Type")}
                    onChange={(nextType) => {
                      onChange(index, { ...structureForType(item, nextType), type: nextType });
                    }}
                    options={CONTRACT_VALUE_TYPES.map((valueType) => ({
                      label: t(CONTRACT_VALUE_TYPE_LABEL_KEYS[valueType], valueType),
                      value: valueType,
                    }))}
                    value={item.type}
                  />
                </div>
                <div
                  className="fs-field md:col-span-9"
                  data-testid="skill-contract-description-field"
                >
                  <label className="fs-field-label" htmlFor={`${title}-description-${index}`}>
                    {t("registry.workflows.simulation.description", "Description")}</label>
                  <input
                    className="fs-input"
                    id={`${title}-description-${index}`}
                    onChange={(event) => onChange(index, { description: event.target.value })}
                    placeholder={t("registry.workflows.simulation.description", "Description")}
                    type="text"
                    value={item.description}
                  />
                </div>
                <div className="flex items-center justify-between gap-3 border-t border-subtle pt-2 md:col-span-3 md:self-end md:border-t-0 md:pt-0">
                  <DsCheckbox
                    checked={item.required}
                    onChange={(checked) => onChange(index, { required: checked })}
                  >
                    {t("react.registry.req", "Req")}</DsCheckbox>
                  <button
                    className="fs-ink-danger"
                    onClick={() => onRemove(index)}
                    type="button"
                  >
                    {t("extensions.repeater.remove", "Remove")}</button>
                </div>
                {structureOf && structuredType ? (
                  <IoStructure
                    contractOptions={contractOptions}
                    direction={structureOf}
                    item={item}
                    onChange={(next) => onChange(index, next)}
                  />
                ) : null}
              </>
            );
          })()}
        </div>
      ))}
      {!items.length ? <div className="fs-table-state">{emptyMessage}</div> : null}
      <div className="flex flex-wrap items-center gap-2">
        <button className="fs-button primary" disabled={saving} onClick={onSave} type="button">
          {saveLabel}
        </button>
        {saveStatus ? <span className={statusClass(saveStatus)}>{saveStatus}</span> : null}
        {!items.length && requiredByDefault ? (
          <span className="fs-field-helper">{t("react.registry.outputs_default_to_required", "Outputs default to required.")}</span>
        ) : null}
      </div>
    </div>
  );
}
