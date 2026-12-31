import { useMemo, useState } from "react";

import { DsAlert } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { fetchJson } from "@/lib/http/client";
import { useI18n } from "@/lib/i18n/useI18n";
import { useHasCapability } from "@/lib/auth/capabilities";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { StructureTable } from "@/pages/registry/shared/structure-editor";
import {
  isStructureSet,
  structureFromSchema,
  structureProblem,
  structureProblemText,
  structureToSchema,
  type StructureDraft,
} from "@/pages/registry/shared/structure-model";

/** The structure itself: readable for all of them, editable when a person made it. */
export function SharedStructurePanel({
  contract,
  onSaved,
}: Readonly<{ contract: Record<string, unknown>; onSaved: () => Promise<unknown> }>) {
  const { t } = useI18n();
  const canAdministerPlatform = useHasCapability("administer_platform");
  const contractId = firstStringFromUnknownValue([contract.contract_id, ""]);
  const kind = contract.kind === "list" ? "list" : "json";
  const derived = contract.projection_mode !== "manual" || Boolean(contract.derived_from_kind);
  const editable = canAdministerPlatform && !derived;
  const skillCount = typeof contract.skill_count === "number" ? contract.skill_count : 0;
  const stored = useMemo(() => structureFromSchema(contract.schema_json, kind), [contract.schema_json, kind]);
  const [edited, setEdited] = useState<StructureDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const draft = edited ?? stored;

  async function save() {
    const problem = structureProblem(draft);
    const schema = structureToSchema(draft, kind);
    if (problem || !schema) {
      setError(structureProblemText(problem || "empty_object", t));
      return;
    }
    setSaving(true);
    setError("");
    try {
      await fetchJson<unknown>(`/api/data-contracts/${encodeURIComponent(contractId)}`, {
        body: JSON.stringify({ schema }),
        method: "PATCH",
      });
      await onSaved();
      setEdited(null);
      setSaved(true);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("react.registry.structure_save_failed", "The structure was not saved."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fs-panel-group">
      <p>
        {derived
          ? t("react.registry.structure_derived_help", "The platform keeps this structure itself, so it is read-only.")
          : t("react.registry.structure_shared_help", "A change here applies to every skill that uses this structure.")}{" "}
        {t("react.registry.structure_used_by", "Skills using it: {count}", { count: skillCount })}
      </p>
      {isStructureSet(draft) || editable ? (
        <StructureTable
          draft={draft}
          kind={kind}
          onChange={editable ? (next) => {
            setEdited(next);
            setSaved(false);
            setError("");
          } : undefined}
        />
      ) : (
        <div className="fs-table-state">{t("react.registry.structure_no_fields", "No fields are described.")}</div>
      )}
      {error ? <DsAlert title={error} tone="danger" /> : null}
      {editable ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button busy={saving} disabled={!edited} onClick={() => ignoreAsyncResult(save())} type="button" variant="primary">
            {t("react.registry.structure_save", "Save structure")}
          </Button>
          <button className="fs-button" disabled={!edited || saving} onClick={() => { setEdited(null); setError(""); }} type="button">
            {t("trash.reset", "Reset")}
          </button>
          {saved ? <span className="fs-field-helper" role="status">{t("react.registry.display_saved_period", "Saved.")}</span> : null}
        </div>
      ) : null}
    </div>
  );
}
