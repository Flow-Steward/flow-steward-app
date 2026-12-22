import { Link } from "react-router";

import { DsAlert } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import type { Draft } from "@/pages/knowledge-base/api";
import { cardPath } from "@/pages/knowledge-base/labels";

/** Cards whose records the source has no more. Publishing the draft unpublishes them. */
export function GoneCards({ draft }: Readonly<{ draft: Draft }>) {
  const { t } = useI18n();
  const gone = draft.gone ?? [];
  if (!gone.length) return null;
  return (
    <DsAlert
      title={t("react.knowledge.gone_title", "Publishing this draft unpublishes {count} cards, because their records are gone from the source", { count: gone.length })}
      tone="warning"
    >
      {draft.held ? <p>{t("react.knowledge.gone_held", "That is more than a fifth of the cards this workflow keeps, so nothing was published without you. If the source was only incomplete, do nothing: the next run corrects this draft.")}</p> : null}
      <details>
        <summary>{t("react.knowledge.gone_list", "Show the cards")}</summary>
        <ul>{gone.map((card) => <li key={card.card_id}><Link className="fs-link" to={cardPath(draft.base_id, card.card_id)}>{card.title}</Link></li>)}</ul>
      </details>
    </DsAlert>
  );
}
