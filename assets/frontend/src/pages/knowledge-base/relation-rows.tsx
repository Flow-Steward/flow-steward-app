import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";

import { DsSelect, SingleCombobox } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchLinkTargets, type CardRelation, type KnowledgeBaseDetail } from "@/pages/knowledge-base/api";
import { kindMeaning, kindReads, relationLabel } from "@/pages/knowledge-base/labels";

const TYPING_MS = 250;

/** One link: what it says and the card it leads to, found in every base the person reads. */
function RelationRow({
  base,
  cardId,
  typeId,
  value,
  onChange,
  onRemove,
}: Readonly<{ base: KnowledgeBaseDetail; cardId?: string; typeId: string; value: CardRelation; onChange: (relation: CardRelation) => void; onRemove: () => void }>) {
  const { t } = useI18n();
  // Nothing is asked for until the field is opened.
  const [typed, setTyped] = useState<string | null>(null);
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    const timer = globalThis.setTimeout(() => setText(typed), typed ? TYPING_MS : 0);
    return () => globalThis.clearTimeout(timer);
  }, [typed]);
  const cards = useQuery({
    queryKey: ["knowledge", "base", base.id, "link-targets", value.kind, text],
    queryFn: () => fetchLinkTargets(base.id, value.kind, text ?? ""),
    enabled: text !== null,
    placeholderData: (previous) => previous,
  });
  const found = (cards.data?.cards ?? []).filter((card) => card.card_id !== cardId);
  const kind = base.relation_kinds.find((item) => item.kind === value.kind);
  const fits = base.relation_kinds.filter((item) => !item.hidden && (!item.from_types.length || item.from_types.some((type) => type.id === typeId)));
  // A link that is there keeps its kind, also when new ones cannot have it.
  const kinds = !kind || fits.includes(kind) ? fits : [...fits, kind];
  const options = kinds.map((item) => ({ value: item.kind, label: kindReads(item, false, t) }));
  return (
    <div className="fs-field">
      <div className="fs-knowledge-row">
        <DsSelect
          ariaLabel={t("react.knowledge.relation_kind", "How it is linked")}
          onChange={(next) => onChange({ ...value, kind: next })}
          options={kind ? options : [...options, { value: value.kind, label: relationLabel(value.relation ?? value.kind, t) }]}
          value={value.kind}
        />
        <SingleCombobox
          ariaLabel={t("react.knowledge.linked_card", "Linked card")}
          loading={cards.isLoading}
          loadingLabel={t("react.knowledge.cards", "Cards")}
          onChange={(id) => onChange({ ...value, card_id: id, title: found.find((card) => card.card_id === id)?.title })}
          onSearch={setTyped}
          options={found.map((card) => ({ value: card.card_id, label: card.title, description: card.base_id === base.id ? card.entity_type : card.base_name }))}
          placeholder={t("react.knowledge.choose_card", "Choose a card")}
          selectedLabel={value.title}
          value={value.card_id}
        />
        <IconButton icon={Trash2} label={t("react.knowledge.remove", "Remove")} onClick={onRemove} />
      </div>
      {kind ? <span className="fs-field-helper">{kindMeaning(kind, t)}</span> : null}
    </div>
  );
}

export function RelationRows({
  base,
  cardId,
  typeId,
  values,
  onChange,
}: Readonly<{ base: KnowledgeBaseDetail; cardId?: string; typeId: string; values: CardRelation[]; onChange: (relations: CardRelation[]) => void }>) {
  const { t } = useI18n();
  return (
    <div className="fs-knowledge-rows">
      {values.map((relation, index) => (
        <RelationRow
          base={base}
          cardId={cardId}
          key={index}
          onChange={(next) => onChange(values.map((row, at) => (at === index ? next : row)))}
          onRemove={() => onChange(values.filter((_, at) => at !== index))}
          typeId={typeId}
          value={relation}
        />
      ))}
      <div>
        <Button onClick={() => onChange([...values, { kind: "related", card_id: "" }])} size="sm" type="button" variant="secondary">
          <Plus aria-hidden="true" />{t("react.knowledge.add_link", "Add a link")}
        </Button>
      </div>
    </div>
  );
}
