import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsCard, DsSelect } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchBases, updateBase, type KnowledgeBase } from "@/pages/knowledge-base/api";
import { basePath, errorText, placeLabel } from "@/pages/knowledge-base/labels";

import { DEFAULT_CONTEXT, DEFAULT_PASSAGE, useSearchLimits } from "@/pages/knowledge-base/use-search-limits";
import "@/pages/knowledge-base/knowledge-base.css";

export function SearchLimits({ limits, disabled }: Readonly<{ limits: ReturnType<typeof useSearchLimits>; disabled: boolean }>) {
  const { t } = useI18n();
  const { values, setValues, valid, reindex } = limits;
  return (
    <fieldset className="fs-field-group" disabled={disabled}>
      <legend>{t("react.knowledge.search_limits", "Search passages and context")}</legend>
      <div className="fs-panel-stack">
        <div className="fs-form-grid">
          <label className="fs-field">
            <span className="fs-field-label">{t("react.knowledge.passage_chars", "Passage size (characters)")}</span>
            <input className="fs-input" max={3000} min={300} onChange={(e) => setValues({ ...values, passage: e.target.value })} required type="number" value={values.passage} />
          </label>
          <label className="fs-field">
            <span className="fs-field-label">{t("react.knowledge.context_chars", "Context per result (characters)")}</span>
            <input className="fs-input" max={12000} min={Number(values.passage) || 300} onChange={(e) => setValues({ ...values, context: e.target.value })} required type="number" value={values.context} />
          </label>
        </div>
        <p className="fs-field-helper">{t("react.knowledge.limits_hint", "Long cards are split automatically. Each result includes the matching passage and nearby passages that fit the context.")}</p>
        {!valid ? <p className="fs-field-helper error" role="alert">{t("react.knowledge.limits_invalid", "Choose 300–3,000 characters per passage. Context must fit one passage and be at most 12,000 characters.")}</p> : null}
        {valid && reindex ? <p className="fs-field-helper">{t("react.knowledge.rebuild_hint", "Saving rebuilds this base’s index. If semantic search is on, changed passages are sent to the embedding provider.")}</p> : null}
        <div><Button onClick={() => setValues({ passage: String(DEFAULT_PASSAGE), context: String(DEFAULT_CONTEXT) })} size="sm" type="button" variant="ghost">{t("react.knowledge.limits_reset", "Restore defaults")}</Button></div>
      </div>
    </fieldset>
  );
}

function BaseLimits({ base }: Readonly<{ base: KnowledgeBase }>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const limits = useSearchLimits(base);
  const save = useMutation({
    mutationFn: () => updateBase(base.id, limits.patch),
    onSuccess: async () => { await client.invalidateQueries({ queryKey: ["knowledge"] }); },
  });
  return (
    <form className="fs-panel-stack" onSubmit={(event) => {
      event.preventDefault();
      if (limits.valid && limits.changed && !save.isPending) save.mutate();
    }}>
      <SearchLimits disabled={save.isPending} limits={limits} />
      {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
      {save.isSuccess && !limits.changed ? <p role="status">{t("react.knowledge.settings_saved", "Settings saved.")}</p> : null}
      <div className="fs-knowledge-actions">
        <Button busy={save.isPending} disabled={!limits.valid || !limits.changed} type="submit">{t("react.knowledge.save_term", "Save")}</Button>
        <Link className="fs-link" to={basePath(base.id)}>{base.name}</Link>
      </div>
    </form>
  );
}

export function KnowledgeSettingsPage() {
  const { t } = useI18n();
  const [id, setId] = useState("");
  const query = useQuery({
    queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(),
    refetchInterval: (state) => state.state.data?.search.state === "on" && state.state.data.search.waiting ? 15000 : false,
  });
  const title = t("react.knowledge.title", "Knowledge Base");
  if (query.isPending) return <PageLoadingState label={title} />;
  const failed = query.isError ? <DsAlert title={errorText(query.error, t)} tone="danger" /> : null;
  if (!query.data) return failed;
  const { search } = query.data;
  const bases = query.data.bases.filter((item) => item.status === "active");
  const base = bases.find((item) => item.id === id) ?? bases[0];
  const status = search.state === "off" ? t("react.knowledge.semantic_off", "Search by meaning is off")
    : search.state === "unavailable" ? t("react.knowledge.semantic_unavailable", "Search by meaning does not work now")
    : search.waiting ? t("react.knowledge.index_waiting", "Passages waiting for indexing — {count}", { count: search.waiting })
    : t("react.knowledge.index_ready", "Semantic search is on. The index is up to date.");
  return (
    <div className="fs-panel-stack">
      {failed}
      <DsCard description={status} title={t("react.settings.semantic_search", "Semantic search")}>
        <div className="fs-knowledge-actions">
          <Link className="fs-link" to="/settings/providers">{t("react.knowledge.open_provider_settings", "Open Chat Models")}</Link>
          <Link className="fs-link" to="/settings/retention">{t("react.knowledge.revision_settings", "Card history in Retention")}</Link>
        </div>
      </DsCard>
      {search.can_manage ? (
        <DsCard title={title}>
          {base ? <div className="fs-panel-stack">
            <div className="fs-field">
              <span className="fs-field-label">{t("react.knowledge.base", "Knowledge base")}</span>
              <DsSelect ariaLabel={t("react.knowledge.base", "Knowledge base")} onChange={setId} options={bases.map((item) => ({ value: item.id, label: item.name, description: placeLabel(item, t) }))} searchable value={base.id} />
            </div>
            <BaseLimits base={base} key={base.id} />
          </div> : <Link className="fs-link" to="/knowledge">{t("react.knowledge.back_to_all", "Open Knowledge Base")}</Link>}
        </DsCard>
      ) : null}
    </div>
  );
}
