import { textOrEmpty } from "@/pages/workflows/detail/detail-helpers";

/** Whether a value says anything: a text, a list with an entry, or an object with a key. */
export function hasValue(value: unknown): boolean {
  if (Array.isArray(value)) return value.some((item) => typeof item !== "string" || Boolean(item.trim()));
  if (value !== null && typeof value === "object") return Object.keys(value).length > 0;
  return Boolean(textOrEmpty(value).trim());
}

/** A number stays a number; anything else, such as `state.inputs.limit`, stays the text it is. */
export const numberOrVariable = (text: string): number | string => (/^\d+$/.test(text.trim()) ? Number(text) : text);
