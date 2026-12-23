import type { CardContent, CardInput, CardType, Source } from "@/pages/knowledge-base/api";
import { fieldsToSend, fromFormValues, toFormFieldValues } from "@/pages/knowledge-base/card-fields-model";

import { standardType, type Fielded } from "@/pages/knowledge-base/standard-model";

/** The card while it is edited: lists of words are typed with commas, and `fields` holds
 * what the inputs hold, here and in `standard`. */
export type CardFormValues = Omit<CardContent, "categories" | "tags"> & {
  categories: string;
  tags: string;
  /** Labels the card came with that have a comma inside; each stays one label. */
  commaLabels: string[];
  owner_user_id: string;
};

export const EMPTY_CARD: CardContent = {
  title: "",
  description: "",
  sources: [],
  categories: [],
  tags: [],
  type_id: "",
  entity_type: "",
  fields: {},
  workflows: [],
  review_by: "",
  valid_from: "",
  valid_to: "",
  relations: [],
};

const typeOf = (types: readonly CardType[], id: string) => types.find((type) => type.id === id);

export function toFormValues(content: CardContent, base: Fielded, owner: string | null = null): CardFormValues {
  return {
    ...EMPTY_CARD,
    ...content,
    fields: toFormFieldValues(typeOf(base.types, content.type_id)?.fields ?? [], content.fields),
    ...(content.standard ? { standard: { ...content.standard, fields: toFormFieldValues(standardType(base, content.standard)?.fields ?? [], content.standard.fields) } } : {}),
    categories: content.categories.join(", "),
    tags: content.tags.join(", "),
    commaLabels: [...content.categories, ...content.tags].filter((label) => label.includes(",") && parts(label).length),
    owner_user_id: owner ?? "",
  };
}

const parts = (value: string) => value.split(",").map((item) => item.trim()).filter(Boolean);

function words(value: string, whole: readonly string[]): string[] {
  const typed = parts(value);
  const labels: string[] = [];
  for (let at = 0; at < typed.length; ) {
    const label = whole.find((item) => parts(item).every((part, index) => typed[at + index] === part));
    labels.push(label ?? typed[at]);
    at += label ? parts(label).length : 1;
  }
  return labels;
}

export function toContent(values: CardFormValues, base: Fielded): CardContent {
  const type = typeOf(base.types, values.type_id);
  return {
    title: values.title.trim(),
    description: values.description.trim(),
    sources: values.sources.filter((source) => source.file_id || source.title.trim() || source.url.trim()),
    categories: words(values.categories, values.commaLabels),
    tags: words(values.tags, values.commaLabels),
    type_id: values.type_id,
    entity_type: type?.name ?? "",
    fields: fromFormValues(type?.fields ?? [], values.fields),
    ...(values.standard ? { standard: { ...values.standard, fields: fromFormValues(standardType(base, values.standard)?.fields ?? [], values.standard.fields) } } : {}),
    workflows: values.workflows,
    review_by: values.review_by,
    valid_from: values.valid_from,
    valid_to: values.valid_to,
    relations: values.relations.filter((relation) => relation.card_id),
  };
}

/** What the server is told of a source: of a document its version and place, no more. */
function sourceInput({ title, url, file_id, version, page, sheet, row }: Source) {
  if (!file_id) return { title, url };
  return { file_id, version, ...(page ? { page } : {}), ...(sheet ? { sheet } : {}), ...(row ? { row } : {}) };
}

/** `savedType` is the type the card has on the server. Under another one, an empty field may
 * have a value from the time the card had that type; it is left out, so the value returns. */
export function toInput(values: CardFormValues, base: Fielded, savedType: string): CardInput {
  const { type_id: typeId, standard, ...content } = toContent(values, base);
  const described = standardType(base, standard);
  return {
    ...content,
    sources: content.sources.map(sourceInput),
    entity_type: typeId,
    fields: fieldsToSend(typeOf(base.types, typeId)?.fields ?? [], values.fields, typeId === savedType),
    ...(standard && described && values.standard ? { standard: { version: standard.version, type: standard.type, fields: fieldsToSend(described.fields, values.standard.fields, true) } } : {}),
    workflows: content.workflows.map((item) => item.workflow_id),
    relations: content.relations.map(({ kind, card_id }) => ({ kind, card_id })),
    ...(values.owner_user_id ? { owner_user_id: values.owner_user_id } : {}),
  };
}
