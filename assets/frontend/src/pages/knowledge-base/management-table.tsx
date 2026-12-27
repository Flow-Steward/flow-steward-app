import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { AdvancedTableFilters, DsDialog, DsSelect, type DsFilterField } from "@/components/shared/design-system";
import { NameSearch } from "@/pages/knowledge-base/name-search";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import type { ManagementBase } from "@/pages/knowledge-base/api";
import { basePath } from "@/pages/knowledge-base/labels";

export function matchesName(name: string, search: string) {
  return name.toLowerCase().includes(search.trim().toLowerCase());
}

/** A link from a base starts filtered. Sidebar links always open the whole table. */
export function useStructureTable(bases: ManagementBase[], section: "types" | "taxonomies", extra: DsFilterField[] = []) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const { baseId = "" } = useParams();
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [search, setSearch] = useState("");
  const [choice, setChoice] = useState<{ run: (base: ManagementBase) => void } | null>(null);
  const fields = [
    { key: "base", label: t("react.knowledge.base", "Knowledge base"), options: bases.map(base => ({ label: base.name, value: base.id })) },
    ...extra,
  ];
  const changeBase = (id: string) => {
    if (id && !bases.find(base => base.id === id)?.types.some(type => type.id === filters.type)) {
      setFilters(current => ({ ...current, type: "" }));
    }
    ignoreAsyncResult(navigate(id ? `${basePath(id)}/${section}` : `/knowledge/${section}`));
  };
  const visible = bases.filter(base => !baseId || base.id === baseId);
  const editable = visible.filter(base => !base.read_only);
  const create = (run: (base: ManagementBase) => void) => {
    if (editable.length === 1) run(editable[0]);
    else setChoice({ run });
  };
  const toolbar = (
    <div className="fs-table-toolbar">
      <AdvancedTableFilters
        fields={fields}
        onChange={(key, value) => key === "base" ? changeBase(value) : setFilters(current => ({ ...current, [key]: value }))}
        onClear={() => { setFilters({}); if (baseId) changeBase(""); }}
        values={{ ...filters, base: baseId }}
      />
      <NameSearch onChange={setSearch} value={search} />
    </div>
  );
  const chooser = choice && (
    <DsDialog description="" eyebrow={t("react.knowledge.title", "Knowledge Base")} onClose={() => setChoice(null)} open title={t("react.knowledge.select_base", "Choose a knowledge base")}>
      <DsSelect
        ariaLabel={t("react.knowledge.base", "Knowledge base")}
        onChange={(id) => {
          const base = editable.find(item => item.id === id);
          if (base) { setChoice(null); choice.run(base); }
        }}
        options={editable.map(base => ({ label: base.name, value: base.id }))}
        placeholder={t("react.knowledge.select_base", "Choose a knowledge base")}
        value=""
      />
    </DsDialog>
  );
  const narrowed = Boolean(baseId || search.trim() || Object.values(filters).some(Boolean));
  const empty = bases.length ? (
    <div className="fs-table-state"><strong>{narrowed ? t("react.knowledge.no_rows", "No matching entries") : t("react.knowledge.nothing_yet", "Nothing here yet")}</strong></div>
  ) : (
    <div className="fs-table-state">
      <strong>{t("react.knowledge.no_bases", "No knowledge bases yet")}</strong>
      <Link className="fs-link" to="/knowledge">{t("react.knowledge.back_to_all", "Open Knowledge Base")}</Link>
    </div>
  );
  return { visible, filters, search, baseId, toolbar, chooser, create, canCreate: editable.length > 0, empty };
}
