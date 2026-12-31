import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { publishDraft, removeDraftCards, submitDraft, type WaitingCard } from "@/pages/knowledge-base/api";
import { draftErrorText, draftPath, errorCode } from "@/pages/knowledge-base/labels";

/** What is asked, about the versions of the cards that were on the page at that moment. */
export type Asked = { what: "publish" | "discard" | "submit"; cards: WaitingCard[] };
const NAMED = 3;
type Failure = { cards: WaitingCard[]; error: unknown };

/** The cards of one draft are decided about together, so that they may name each other. */
function byDraft(cards: WaitingCard[]): WaitingCard[][] {
  const groups = new Map<string, WaitingCard[]>();
  cards.forEach((card) => groups.set(card.draft_id, [...(groups.get(card.draft_id) ?? []), card]));
  return [...groups.values()];
}

/** Asks about cards that wait in drafts, does what was answered and says what was refused.
 * `onDone` gets the cards that can be tried again as they are. */
export function CardDecisions({ asked, baseId, baseName, onClose, onDone }: Readonly<{
  asked: Asked | null;
  baseId: string;
  baseName: string;
  onClose: () => void;
  onDone: (left: WaitingCard[], failed: boolean) => void;
}>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const decide = useMutation({
    mutationFn: async ({ what, cards }: Asked) => {
      const failed: Failure[] = [];
      for (const group of byDraft(cards)) {
        const [{ draft_id: draftId, draft_revision: revision }] = group;
        const ids = group.map((card) => card.card_id);
        try {
          if (what === "publish") await publishDraft(baseId, draftId, revision, false, ids);
          else if (what === "submit") await submitDraft(baseId, draftId, revision, ids);
          else await removeDraftCards(baseId, draftId, revision, ids);
        } catch (error) {
          failed.push({ cards: group, error });
        }
      }
      return failed;
    },
    onSuccess: async (failed) => {
      onClose();
      // In a newer version the person looks and chooses again.
      onDone(failed.filter(({ error }) => errorCode(error) !== "knowledge_draft_changed").flatMap(({ cards }) => cards), failed.length > 0);
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    },
  });
  const count = asked?.cards.length ?? 0;
  const named = (cards: WaitingCard[]) => [
    ...cards.slice(0, NAMED).map((card) => card.title || t("react.knowledge.untitled", "Untitled")),
    ...(cards.length > NAMED ? [t("react.shared.additional_objects_count", "and {count} more", { count: cards.length - NAMED })] : []),
  ].join(", ");
  const dialog = {
    eyebrow: baseName,
    objects: asked?.cards.map((card) => card.title || t("react.knowledge.untitled", "Untitled")),
    onCancel: onClose,
    onConfirm: () => asked && decide.mutate(asked),
    pending: decide.isPending,
  };
  const titles = {
    publish: t("react.knowledge.cards_not_published", "Some cards were not published"),
    discard: t("react.knowledge.cards_not_discarded", "Some cards were not discarded"),
    submit: t("react.knowledge.cards_not_sent", "Some cards were not sent"),
  };
  return (
    <>
      {decide.data?.length && !asked ? (
        <DsAlert title={titles[decide.variables.what]} tone="warning">
          <ul>
            {decide.data.map(({ cards, error }) => (
              <li key={cards[0].draft_id}>
                <strong>{named(cards)}</strong>: {draftErrorText(error, t)}{" "}
                {errorCode(error).startsWith("knowledge_batch") ? <Link className="fs-link" to={draftPath(baseId, cards[0].draft_id)}>{t("react.knowledge.open_draft", "Open the draft")}</Link> : null}
              </li>
            ))}
          </ul>
        </DsAlert>
      ) : null}
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.publish", "Publish")}
        confirmTone="primary"
        consequence={t("react.knowledge.publish_cards_consequence", "Everyone who can read this knowledge base will see them at once.")}
        irreversible={false}
        open={asked?.what === "publish"}
        pendingLabel={t("react.knowledge.publishing", "Publishing…")}
        title={t("react.knowledge.publish_cards_question", "Publish selected cards ({count})?", { count })}
      />
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.submit", "Send for review")}
        confirmTone="primary"
        consequence={t("react.knowledge.submit_cards_consequence", "An administrator publishes them or returns them to you with a comment.")}
        irreversible={false}
        open={asked?.what === "submit"}
        pendingLabel={t("react.knowledge.sending", "Sending…")}
        title={t("react.knowledge.submit_cards_question", "Send selected cards for review ({count})?", { count })}
      />
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.bulk_discard", "Discard selected")}
        consequence={t("react.knowledge.discard_cards_consequence", "Cards that were never published are gone, and so are the links to them. A published card stays as it is published now; only its new version is lost.")}
        open={asked?.what === "discard"}
        pendingLabel={t("react.knowledge.discarding", "Discarding…")}
        title={t("react.knowledge.discard_cards_question", "Discard selected cards ({count})?", { count })}
      />
    </>
  );
}
