import { useMemo, useState } from "react";

import { DsAlert } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { StructureExampleForm, StructureTable } from "@/pages/registry/shared/structure-editor";
import {
  isStructureSet,
  structureFromSchema,
  structureProblem,
  structureProblemText,
  structureToSchema,
  structureWithOneField,
  type JsonSchema,
  type StructureDraft,
} from "@/pages/registry/shared/structure-model";

/** The structure itself: readable for all of them, editable when a person made it. */
export function SharedStructurePanel({
  contract,
  editable,
  onEdit,
  onSave,
  platformMade,
  saving,
}: Readonly<{
  contract: Record<string, unknown>;
  editable: boolean;
  /** An edit started: the result of the last save no longer applies. */
  onEdit: () => void;
  onSave: (schema: JsonSchema) => Promise<boolean | null>;
  platformMade: boolean;
  saving: boolean;
}>) {
  const { t } = useI18n();
  const kind = contract.kind === "list" ? "list" : "json";
  const skillCount = typeof contract.skill_count === "number" ? contract.skill_count : 0;
  const stored = useMemo(() => structureFromSchema(contract.schema_json, kind), [contract.schema_json, kind]);
  const [edited, setEdited] = useState<StructureDraft | null>(null);
  const [pasting, setPasting] = useState(false);
  const [problem, setProblem] = useState("");
  const draft = edited ?? stored;
  const isSet = isStructureSet(draft);

  function edit(next: StructureDraft | null) {
    setEdited(next);
    setPasting(false);
    setProblem("");
    onEdit();
  }

  async function save() {
    const found = structureProblem(draft);
    const schema = structureToSchema(draft, kind);
    if (found || !schema) {
      setProblem(structureProblemText(found || "empty_object", t));
      return;
    }
    setProblem("");
    if (await onSave(schema)) {
      setEdited(null);
    }
  }

  return (
    <div className="fs-panel-group">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="fs-field-helper m-0">
          {platformMade
            ? t("react.registry.structure_derived_help", "The platform keeps this structure itself, so it is read-only.")
            : t("react.registry.structure_shared_help", "A change here applies to every skill that uses this structure.")}{" "}
          {t("react.registry.structure_used_by", "Skills using it: {count}", { count: skillCount })}
        </p>
        {editable && isSet && !pasting ? (
          <button className="fs-button" onClick={() => setPasting(true)} type="button">
            {t("react.registry.structure_paste_example", "Paste example JSON")}
          </button>
        ) : null}
      </div>

      {pasting ? (
        <StructureExampleForm kind={kind} onCancel={() => setPasting(false)} onCreate={edit} replaces={isSet} />
      ) : null}

      {!pasting && isSet ? <StructureTable draft={draft} kind={kind} onChange={editable ? edit : undefined} /> : null}

      {!pasting && !isSet && editable ? (
        <>
          <DsAlert title={t("react.registry.structure_missing_title", "The structure is not set.")} tone="warning">
            {t("react.registry.structure_missing_help", "The model can return anything here, and missing or misnamed fields will not be noticed.")}
          </DsAlert>
          <div className="flex flex-wrap gap-2">
            <button className="fs-button primary" onClick={() => setPasting(true)} type="button">
              {t("react.registry.structure_paste_example", "Paste example JSON")}
            </button>
            <button className="fs-button" onClick={() => edit(structureWithOneField())} type="button">
              {t("react.registry.structure_add_by_hand", "Add fields by hand")}
            </button>
          </div>
        </>
      ) : null}
      {!isSet && !editable ? (
        <div className="fs-table-state">{t("react.registry.structure_no_fields", "No fields are described.")}</div>
      ) : null}

      {problem ? <DsAlert title={problem} tone="danger" /> : null}
      {editable && !pasting && (isSet || edited) ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            busy={saving}
            busyLabel={t("react.settings.saving", "Saving…")}
            disabled={!edited}
            onClick={() => ignoreAsyncResult(save())}
            type="button"
            variant="primary"
          >
            {t("react.registry.structure_save", "Save structure")}
          </Button>
          <button className="fs-button" disabled={!edited || saving} onClick={() => edit(null)} type="button">
            {t("trash.reset", "Reset")}
          </button>
        </div>
      ) : null}
    </div>
  );
}
