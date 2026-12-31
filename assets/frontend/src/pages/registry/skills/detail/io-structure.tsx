import { useMemo, useState } from "react";
import { Link } from "react-router";

import { DsAlert, DsBadge } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { StructureExampleForm, StructureTable, type StructureDirection } from "@/pages/registry/shared/structure-editor";
import {
  countFields,
  isStructureSet,
  structureFromSchema,
  structureWithOneField,
  type StructureDraft,
  type StructureKind,
} from "@/pages/registry/shared/structure-model";

import type { ContractDraftItem, DataContractOption } from "./contract-editor";
import { isDerivedStructureId, isOwnStructureId, itemStructure, structureKindOf } from "./contract-items";

function sharedFieldNames(contract: DataContractOption): string {
  const draft = structureFromSchema(contract.schema, contract.kind === "list" ? "list" : "json");
  return draft.fields.map((field) => field.name).join(", ");
}

/** What a JSON or list field of a skill must contain: its own fields, or a shared structure. */
export function IoStructure({
  contractOptions,
  direction,
  item,
  onChange,
}: Readonly<{
  contractOptions: DataContractOption[];
  direction: StructureDirection;
  item: ContractDraftItem;
  onChange: (next: Partial<ContractDraftItem>) => void;
}>) {
  const { t } = useI18n();
  const [mode, setMode] = useState<"edit" | "example" | "pick">("edit");
  const kind: StructureKind = structureKindOf(item.type) || "json";
  const linkedId = item.contract_id && !isOwnStructureId(item.contract_id) && !isDerivedStructureId(item.contract_id)
    ? item.contract_id
    : "";
  const linked = linkedId ? contractOptions.find((option) => option.id === linkedId) : undefined;
  const linkedSchema = linked?.schema ?? item.linkedSchema;
  // Row ids are made when a schema is read, so the reading must not repeat on every render.
  const draft = useMemo<StructureDraft>(
    () => (linkedId ? structureFromSchema(linkedSchema, kind) : itemStructure(item, kind)),
    [item, kind, linkedId, linkedSchema],
  );
  const isSet = Boolean(linkedId) || isStructureSet(draft);
  const choices = contractOptions.filter(
    (option) => option.kind === kind && option.enabled && !isDerivedStructureId(option.id),
  );
  const setOwn = (structure: StructureDraft) => {
    onChange({ contract_id: "", structure });
    setMode("edit");
  };
  const exampleButton = (className: string) => (
    <button className={className} onClick={() => setMode("example")} type="button">
      {t("react.registry.structure_paste_example", "Paste example JSON")}
    </button>
  );
  const pickButton = (className: string) => (choices.length ? (
    <button className={className} onClick={() => setMode("pick")} type="button">
      {t("react.registry.structure_use_existing", "Use existing structure")}
    </button>
  ) : null);

  return (
    <section
      aria-label={t("react.registry.structure_of", "Structure of {name}", { name: item.name || (direction === "input" ? t("react.registry.structure_this_input", "this input") : t("react.registry.structure_this_output", "this output")) })}
      className="fs-surface-radius grid min-w-0 gap-3 border border-subtle bg-surface p-3 md:col-span-12"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="fs-field-label m-0">{t("react.registry.structure", "Structure")}</h3>
          {isSet ? null : <DsBadge tone="orange">{t("react.registry.structure_not_set", "Not set")}</DsBadge>}
          {isSet && draft.fields.length ? (
            <DsBadge>{t("react.registry.structure_field_count", "Fields: {count}", { count: countFields(draft.fields) })}</DsBadge>
          ) : null}
        </div>
        {isSet && mode === "edit" ? (
          <div className="flex flex-wrap gap-1">
            {exampleButton("fs-button ghost sm")}
            {pickButton("fs-button ghost sm")}
          </div>
        ) : null}
      </div>

      {mode === "edit" && !isSet ? (
        <>
          <DsAlert title={t("react.registry.structure_missing_title", "The structure is not set.")} tone="warning">
            {direction === "input"
              ? t("react.registry.structure_input_missing_help", "The skill starts with anything here, and missing or misnamed fields will not be noticed.")
              : t("react.registry.structure_missing_help", "The model can return anything here, and missing or misnamed fields will not be noticed.")}
          </DsAlert>
          <div className="flex flex-wrap gap-2">
            {exampleButton("fs-button primary")}
            <button className="fs-button" onClick={() => setOwn(structureWithOneField())} type="button">
              {t("react.registry.structure_add_by_hand", "Add fields by hand")}
            </button>
            {pickButton("fs-button")}
          </div>
        </>
      ) : null}

      {mode === "example" ? (
        <StructureExampleForm direction={direction} kind={kind} onCancel={() => setMode("edit")} onCreate={setOwn} replaces={isSet} />
      ) : null}

      {mode === "pick" ? (
        <div className="grid gap-3">
          <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
            {choices.map((option) => (
              <button
                className="fs-surface-radius fs-surface-inset grid content-start gap-1 border border-subtle p-3 text-left"
                key={option.id}
                onClick={() => {
                  onChange({ contract_id: option.id, structure: undefined });
                  setMode("edit");
                }}
                type="button"
              >
                <span className="fs-field-label">{option.label}</span>
                <span className="fs-field-helper break-words">{sharedFieldNames(option)}</span>
                <span className="fs-field-helper">
                  {t("react.registry.structure_used_by", "Skills using it: {count}", { count: option.skillCount })}
                </span>
              </button>
            ))}
          </div>
          <div>
            <button className="fs-button" onClick={() => setMode("edit")} type="button">
              {t("extensions.repeater.cancel", "Cancel")}
            </button>
          </div>
        </div>
      ) : null}

      {mode === "edit" && isSet ? (
        <>
          {linkedId ? (
            <div className="fs-surface-radius fs-surface-inset flex flex-wrap items-center justify-between gap-2 border border-subtle p-3">
              <span>
                {t("react.registry.structure_shared", "Shared structure:")}{" "}
                {linked ? (
                  <Link className="fs-link" to={`/registry/data-contracts/${encodeURIComponent(linkedId)}`}>{linked.label}</Link>
                ) : linkedId}
                {". "}
                {t("react.registry.structure_shared_read_only", "It is read-only here, because other skills can use it too.")}
                {direction === "input"
                  ? ` ${t("react.registry.structure_input_shared_help", "It only describes this input. Make your own copy to have the input checked before the model runs.")}`
                  : ""}
              </span>
              {linkedSchema ? (
                <button className="fs-button" onClick={() => setOwn(draft)} type="button">
                  {t("react.registry.structure_make_copy", "Make own copy")}
                </button>
              ) : null}
            </div>
          ) : null}
          {isStructureSet(draft) ? (
            <StructureTable
              direction={direction}
              draft={draft}
              kind={kind}
              onChange={linkedId ? undefined : (structure) => onChange({ contract_id: "", structure })}
            />
          ) : null}
        </>
      ) : null}
    </section>
  );
}
