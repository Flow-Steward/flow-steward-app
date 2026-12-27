import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { Link } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { useI18n } from "@/lib/i18n/useI18n";
import { deleteType, type CardType, type KnowledgeBaseDetail } from "@/pages/knowledge-base/api";
import { basePath, errorText } from "@/pages/knowledge-base/labels";

type Props = {
  base: Pick<KnowledgeBaseDetail, "name" | "id" | "taxonomy">;
  type: Pick<CardType, "id" | "name" | "card_count">;
  compact?: boolean;
  disabled?: boolean;
  onDeleted?: () => void;
};

export function DeleteTypeAction({ base, type, compact, disabled, onDeleted }: Readonly<Props>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const remove = useMutation({
    mutationFn: () => deleteType(base.id, type.id),
    onSuccess: async () => {
      setOpen(false);
      onDeleted?.();
      await client.invalidateQueries({ queryKey: ["knowledge"] });
    },
  });
  const linked = base.taxonomy?.groups.some(group => group.type_ids.includes(type.id));
  const label = t("react.knowledge.delete_type", "Delete type");
  const cancel = () => { setOpen(false); remove.reset(); };
  return <>
    {compact
      ? <IconButton tooltipInViewport icon={Trash2} label={t("react.knowledge.delete_type_named", "Delete type {name}", { name: type.name })} onClick={() => setOpen(true)} size="small" />
      : <Button disabled={disabled} onClick={() => setOpen(true)} type="button" variant="ghost-danger">{label}</Button>}
    {open && (type.card_count || linked ? (
      <DsDialog description="" eyebrow={base.name} onClose={cancel} open
        title={t("react.knowledge.type_used", "“{name}” is in use", { name: type.name })}
        footer={<Button onClick={cancel} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>}>
        {type.card_count > 0 && <p>
          {t("react.knowledge.type_cards", "Published cards using this type: {count}. Assign them another type before deleting it.", { count: type.card_count })}{" "}
          <Link className="fs-link" state={{ cardType: type.id }} to={basePath(base.id)}>{t("react.knowledge.back_to_cards", "Open the cards")}</Link>
        </p>}
        {linked && <p>
          {t("react.knowledge.type_taxonomies", "Remove this type from its taxonomies before deleting it.")}{" "}
          <Link className="fs-link" to={`${basePath(base.id)}/taxonomies`}>{t("react.knowledge.taxonomies", "Taxonomies")}</Link>
        </p>}
      </DsDialog>
    ) : (
      <ConfirmActionDialog
        confirmLabel={label}
        consequence={t("react.knowledge.delete_type_consequence", "No published card has this type now. Its fields and the settings of its list are deleted.")}
        error={remove.isError ? errorText(remove.error, t) : ""}
        eyebrow={base.name}
        onCancel={cancel}
        onConfirm={() => remove.mutate()}
        open
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.deleting", "Deleting…")}
        title={t("react.knowledge.delete_type_question", "Delete the type “{name}”?", { name: type.name })}
      />
    ))}
  </>;
}
