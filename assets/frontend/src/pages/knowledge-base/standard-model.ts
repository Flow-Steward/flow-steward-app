import type { CardStandard, FieldProblem, KnowledgeBaseDetail, StandardType, SystemDescription } from "@/pages/knowledge-base/api";
import type { I18nContextValue } from "@/lib/i18n/context";

/** What the fields of a card are read with: the base's own types and the standard. */
export type Fielded = Pick<KnowledgeBaseDetail, "types" | "system">;

const newest = (system: SystemDescription | undefined) => system?.standards[system.standards.length - 1];

/** The types a list can be narrowed to, by the newest version of the standard. */
export const describedTypes = (base: Fielded): StandardType[] => newest(base.system)?.types ?? [];

/** The type of a described card, by the version the card follows. */
export function standardType(base: Fielded | undefined, standard: Pick<CardStandard, "version" | "type"> | undefined): StandardType | undefined {
  if (!standard) return undefined;
  const version = base?.system?.standards.find((item) => item.version === standard.version) ?? newest(base?.system);
  return version?.types.find((item) => item.type === standard.type);
}

/** What the check of the standard found in one field, in the reader's language. */
export function standardProblemText(problem: FieldProblem, t: I18nContextValue["t"]): string {
  switch (problem.code) {
    case "required":
      return t("react.knowledge.problem_standard_required", "Fill this in. If nobody knows it, write a question about it under “Not known”.");
    case "no_source":
      return t("react.knowledge.problem_no_source", "No source confirms this. Name it under “Confirms” of a source, or write a question about it under “Not known”.");
    case "secret":
      return t("react.knowledge.problem_secret", "This looks like a password or a key. Take it out.");
    default:
      return problem.message;
  }
}
