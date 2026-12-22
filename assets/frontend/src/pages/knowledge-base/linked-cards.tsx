import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { DsAlert, DsSelect } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchCards, type CardView, type ComputedLinks, type KnowledgeBaseDetail, type LinkedCard, type LinkedTo } from "@/pages/knowledge-base/api";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { relationLabel } from "@/pages/knowledge-base/labels";
import { ANY_LINK, linkChoices, linkSteps, linkedPath } from "@/pages/knowledge-base/linked-to";

/** What the company's data links to a card, with how often and when it was counted. */
function CountedLinks({ card, group }: Readonly<{ card: CardView; group: ComputedLinks }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const term = t("react.knowledge.counted_links", "{relation}, from data", { relation: relationLabel(group.relation, t) });
  return (
    <CatalogFact term={term}>
      <ul aria-label={term} className="fs-knowledge-names">
        {group.cards.map((link) => (
          <li key={link.card_id}>
            <span>
              <Link className="fs-link" to={link.path}>{link.title}</Link>
              <span className="fs-knowledge-meta"> · {t("react.knowledge.counted_cases", "cases: {count}", { count: link.cases })}</span>
            </span>
          </li>
        ))}
        {group.total > group.cards.length ? (
          <li><Link className="fs-link" to={linkedPath(group.base_id, group.linked_to)}>{t("react.knowledge.show_all_linked", "Show all: {count}", { count: group.total })}</Link></li>
        ) : null}
      </ul>
      <span className="fs-knowledge-meta">
        {group.base_id === card.base_id ? null : `${group.base_name} · `}
        {t("react.knowledge.counted_at", "Counted {date}", { date: formatUserDateTime(group.calculated_at, timezone) })}
      </span>
    </CatalogFact>
  );
}

/** The cards linked to a card, kind by kind. Of a long list only the first are here. */
export function LinkedCards({ card }: Readonly<{ card: CardView }>) {
  const { t } = useI18n();
  const groups = new Map<string, LinkedCard[]>();
  card.relations.forEach((link) => groups.set(link.relation, [...(groups.get(link.relation) ?? []), link]));
  const counted = card.computed_relations ?? [];
  if (!groups.size && !counted.length) return null;
  return (
    <>
      {[...groups].map(([relation, links]) => (
        <CatalogFact key={relation} term={relationLabel(relation, t)}>
          <ul aria-label={relationLabel(relation, t)} className="fs-knowledge-names">
            {links.map((link) => (
              <li key={link.card_id}>
                <span>
                  <Link className="fs-link" to={link.path}>{link.title}</Link>
                  {link.base_id === card.base_id ? null : <span className="fs-knowledge-meta"> · {link.base_name}</span>}
                </span>
              </li>
            ))}
            {(card.more_relations ?? []).filter((more) => more.relation === relation).map((more) => (
              <li key={more.base_id}>
                <Link className="fs-link" to={linkedPath(more.base_id, more.linked_to)}>
                  {more.base_id === card.base_id
                    ? t("react.knowledge.show_all_linked", "Show all: {count}", { count: more.total })
                    : t("react.knowledge.show_all_linked_in", "Show all in “{base}”: {count}", { base: more.base_name, count: more.total })}
                </Link>
              </li>
            ))}
          </ul>
        </CatalogFact>
      ))}
      {counted.map((group) => <CountedLinks card={card} group={group} key={`${group.relation}/${group.base_id}`} />)}
      <CatalogFact term={t("react.knowledge.links", "Links to other cards")}>
        <Link className="fs-link" to={linkedPath(card.base_id, { card_id: card.card_id, kinds: [], hops: 1 })}>{t("react.knowledge.open_linked_list", "Open as a list")}</Link>
      </CatalogFact>
    </>
  );
}

/** Which links the list and the search of a base follow, and from which card. */
export function LinkedCondition({ base, linked, onChange }: Readonly<{ base: KnowledgeBaseDetail; linked: LinkedTo; onChange: (linked: LinkedTo | null) => void }>) {
  const { t } = useI18n();
  const query = useQuery({
    queryKey: ["knowledge", "base", base.id, "linked-to", linked.card_id],
    queryFn: () => fetchCards(base.id, { linked_to: linked.card_id, limit: "1" }),
    retry: false,
  });
  const clear = <Button onClick={() => onChange(null)} size="sm" type="button" variant="secondary">{t("react.knowledge.show_all_cards", "Show all cards")}</Button>;
  if (query.isError) {
    return <DsAlert title={t("react.knowledge.linked_gone", "The card these links start from is not available")} tone="warning">{clear}</DsAlert>;
  }
  const card = query.data?.linked_to;
  const steps = linkSteps(linked);
  const choices = [{ value: ANY_LINK, label: t("react.knowledge.any_link", "Any link") }, ...linkChoices(base.relation_kinds, t)];
  const names = [t("react.knowledge.first_link", "Link"), t("react.knowledge.second_link", "Then")];
  const far = t("react.knowledge.how_far", "How far");
  return (
    <section aria-label={t("react.knowledge.linked_only", "Only linked cards")} className="fs-card">
      <div className="fs-card-body fs-dialog-form">
        <span className="fs-knowledge-actions">
          <span>
            {t("react.knowledge.linked_to_card", "Only cards linked to:")}{" "}
            {card ? <Link className="fs-link" to={card.path}>{card.title}</Link> : "…"}
          </span>
          {clear}
        </span>
        <div className="fs-form-grid">
          <div className="fs-field">
            <span className="fs-field-label">{far}</span>
            <DsSelect
              ariaLabel={far}
              onChange={(hops) => onChange({ ...linked, hops: hops === "2" ? 2 : 1, kinds: hops === "2" ? [steps[0], ANY_LINK] : [steps[0]] })}
              options={[
                { value: "1", label: t("react.knowledge.linked_directly", "Linked directly") },
                { value: "2", label: t("react.knowledge.linked_through", "Through one card between them") },
              ]}
              value={String(linked.hops)}
            />
          </div>
          {steps.map((step, index) => (
            <div className="fs-field" key={names[index]}>
              <span className="fs-field-label">{names[index]}</span>
              <DsSelect ariaLabel={names[index]} onChange={(kind) => onChange({ ...linked, kinds: steps.map((item, at) => (at === index ? kind : item)) })} options={choices} value={step} />
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
