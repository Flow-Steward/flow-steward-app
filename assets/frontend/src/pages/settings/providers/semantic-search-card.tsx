import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { DsAlert, DsBadge, DsCard, DsSelect } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { isHttpError } from "@/lib/http/errors";
import { isApiEnvelope } from "@/lib/http/types";
import type { I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import { providerErrorMessage } from "@/lib/utils/model-provider-state";
import {
  fetchEmbeddingSettings,
  selectEmbeddingProvider,
  type EmbeddingSettings,
} from "@/pages/settings/shared/api";

/** Under the providers key, so creating, verifying or deleting a provider refreshes it. */
const EMBEDDING_QUERY_KEY = ["settings", "providers", "embedding"];
const OFF = "off";

function saveErrorMessage(error: unknown, t: I18nContextValue["t"]): string {
  const payload = isHttpError(error) ? error.payload : null;
  const details = isApiEnvelope(payload) ? payload.error : payload;
  const code = details && typeof details === "object" && "code" in details ? details.code : null;
  return providerErrorMessage(
    code,
    t("react.settings.semantic_search_save_failed", "Semantic search could not be changed."),
    t,
  );
}

function StatusBadge({ status }: Readonly<{ status: EmbeddingSettings["status"] }>) {
  const { t } = useI18n();
  if (status === "ready") {
    return <DsBadge tone="green">{t("react.settings.semantic_search_on", "On")}</DsBadge>;
  }
  if (status === "unavailable") {
    return <DsBadge tone="orange">{t("react.settings.semantic_search_not_working", "Not working")}</DsBadge>;
  }
  return <DsBadge>{t("react.settings.semantic_search_off", "Off")}</DsBadge>;
}

/** Settings -> Chat Models: which provider's key builds the vectors for search by meaning. */
export function SemanticSearchCard() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  // The option picked in the select; until one is picked it shows the saved one.
  const [picked, setPicked] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "success" | "danger"; text: string } | null>(null);

  const settingsQuery = useQuery({ queryKey: EMBEDDING_QUERY_KEY, queryFn: fetchEmbeddingSettings });
  const settings = settingsQuery.data;
  const saved = settings?.provider_id || OFF;
  const choice = picked ?? saved;

  const mutation = useMutation({
    mutationFn: (value: string) => selectEmbeddingProvider(value === OFF ? "" : value),
    onSuccess: (view) => {
      queryClient.setQueryData(EMBEDDING_QUERY_KEY, view);
      setPicked(null);
      setNotice({
        tone: "success",
        text: view.provider_id
          ? t("react.settings.semantic_search_saved_on", "Semantic search is on. Published knowledge and workflows are indexed in the background.")
          : t("react.settings.semantic_search_saved_off", "Semantic search is off."),
      });
    },
    onError: (error) => setNotice({ tone: "danger", text: saveErrorMessage(error, t) }),
  });

  const options = [
    { value: OFF, label: t("react.settings.semantic_search_off", "Off") },
    ...(settings?.providers ?? []).map((provider) => ({ value: provider.id, label: provider.name })),
  ];
  if (!options.some((option) => option.value === saved)) {
    options.push({
      value: saved,
      label: t("react.settings.semantic_search_current_unavailable", "Current provider (unavailable)"),
    });
  }

  return (
    <DsCard
      description={t("react.settings.semantic_search_description", "Finds records by meaning, not only by exact words. Company knowledge, agent memory and workflow search use it.")}
      title={t("react.settings.semantic_search", "Semantic search")}
    >
      {settingsQuery.isError ? (
        <DsAlert title={t("react.settings.semantic_search_load_failed", "Semantic search settings could not be loaded.")} tone="danger" />
      ) : null}
      {settings ? (
        <div className="fs-panel-stack">
          <p><StatusBadge status={settings.status} /></p>
          {settings.status === "unavailable" ? (
            <DsAlert
              title={t("react.settings.semantic_search_unavailable", "The selected provider is missing or its verification expired. Verify it in the list above, or choose another one.")}
              tone="warning"
            />
          ) : null}
          <div className="fs-field">
            <span className="fs-field-label" id="semantic-search-provider-label">{t("project_edit.ai_models.provider", "Provider")}</span>
            <DsSelect
              ariaLabel={t("project_edit.ai_models.provider", "Provider")}
              disabled={mutation.isPending}
              id="semantic-search-provider"
              labelledBy="semantic-search-provider-label"
              onChange={setPicked}
              options={options}
              value={choice}
            />
            <p className="fs-field-helper">
              {settings.providers.length
                ? t("react.settings.semantic_search_help", "Texts are sent to OpenAI to build the search index. Model: {model}.", { model: settings.model })
                : t("react.settings.semantic_search_no_provider", "Add and verify a provider of type OpenAI (official) first. It needs an OpenAI API key; a ChatGPT subscription does not replace it.")}
            </p>
          </div>
          <div className="fs-footer-actions">
            <Button
              busy={mutation.isPending}
              busyLabel={t("react.settings.saving", "Saving…")}
              disabled={choice === saved || mutation.isPending}
              onClick={() => {
                setNotice(null);
                mutation.mutate(choice);
              }}
              type="button"
              variant="primary"
            >
              {t("registry.common.save", "Save")}
            </Button>
          </div>
        </div>
      ) : null}
      {notice ? <DsAlert title={notice.text} tone={notice.tone} /> : null}
    </DsCard>
  );
}
