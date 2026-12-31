import type { I18nContextValue } from "@/lib/i18n/context";
import {
  isStructureSet,
  structureFromSchema,
  structureProblem,
  structureProblemText,
  structureToSchema,
  type JsonSchema,
  type StructureDraft,
  type StructureKind,
} from "@/pages/registry/shared/structure-model";

import type { ContractDraftItem } from "./contract-editor";

/** The kind of structure a value of this type can have; empty for plain values. */
export function structureKindOf(valueType: string): StructureKind | "" {
  const type = valueType.trim().toLowerCase();
  if (type === "json" || type === "object") {
    return "json";
  }
  return type === "list" || type === "array" ? "list" : "";
}

/** A structure that belongs to one field of one skill; the server makes its id. */
export function isOwnStructureId(contractId: string): boolean {
  return contractId.startsWith("skill_io:");
}

/** Made by the platform from a field's type alone: it says nothing about the content. */
export function isDerivedStructureId(contractId: string): boolean {
  return contractId.startsWith("auto.");
}

export function itemStructure(item: ContractDraftItem, kind: StructureKind): StructureDraft {
  return item.structure ?? structureFromSchema(item.schema, kind);
}

/** The structure after the type changed: rows move between JSON and list, a plain value has none. */
export function structureForType(item: ContractDraftItem, nextType: string): Partial<ContractDraftItem> {
  const from = structureKindOf(item.type);
  const to = structureKindOf(nextType);
  if (!from || from === to) {
    return {};
  }
  if (!to) {
    return { contract_id: "", schema: null, structure: undefined };
  }
  const draft = itemStructure(item, from);
  return {
    contract_id: "",
    schema: null,
    structure: draft.editable ? { ...draft, itemType: "object", schema: null } : undefined,
  };
}

/** Why the outputs cannot be saved yet, or an empty string. */
export function outputsProblem(items: ContractDraftItem[], t: I18nContextValue["t"]): string {
  for (const item of items) {
    const kind = structureKindOf(item.type);
    const draft = kind ? itemStructure(item, kind) : null;
    if (!draft || !isStructureSet(draft)) {
      continue;
    }
    if (!item.name.trim()) {
      return t("react.registry.structure_output_needs_name", "Give every output with a structure a name.");
    }
    const problem = structureProblem(draft);
    if (problem) {
      return `${item.name.trim()}: ${structureProblemText(problem, t)}`;
    }
  }
  return "";
}

export function outputsWithoutStructure(items: ContractDraftItem[]): number {
  return items.filter((item) => {
    const kind = structureKindOf(item.type);
    if (!kind || !item.name.trim()) {
      return false;
    }
    const linked = item.contract_id && !isDerivedStructureId(item.contract_id);
    return !linked && !isStructureSet(itemStructure(item, kind));
  }).length;
}

export type ContractItemPayload = {
  contract_id: string;
  description: string;
  name: string;
  required: boolean;
  schema?: JsonSchema;
  type: string;
};

/** The rows as the API takes them; rows without a name are dropped. */
export function contractItemsPayload(items: ContractDraftItem[]): ContractItemPayload[] {
  return items
    .filter((item) => Boolean(item.name.trim()))
    .map((item) => {
      const kind = structureKindOf(item.type);
      const contractId = item.contract_id.trim();
      const linked = Boolean(contractId) && !isOwnStructureId(contractId) && !isDerivedStructureId(contractId);
      const schema = kind && !linked ? structureToSchema(itemStructure(item, kind), kind) : null;
      return {
        contract_id: kind && !isOwnStructureId(contractId) && !schema ? contractId : "",
        description: item.description.trim(),
        name: item.name.trim(),
        required: item.required,
        type: item.type.trim() || "text",
        ...(schema ? { schema } : {}),
      };
    });
}
