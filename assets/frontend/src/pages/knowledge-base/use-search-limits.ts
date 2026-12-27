import { useState } from "react";

import type { KnowledgeBase } from "@/pages/knowledge-base/api";

export const DEFAULT_PASSAGE = 1500;
export const DEFAULT_CONTEXT = 2500;

export function useSearchLimits(base?: KnowledgeBase) {
  const initialPassage = base?.passage_chars ?? DEFAULT_PASSAGE;
  const initialContext = base?.context_chars ?? DEFAULT_CONTEXT;
  // Until somebody types, the form shows what is saved, also when a colleague changed it.
  const [typed, setValues] = useState<{ passage: string; context: string } | null>(null);
  const values = typed ?? { passage: String(initialPassage), context: String(initialContext) };
  const passage = Number(values.passage);
  const context = Number(values.context);
  const valid = Number.isInteger(passage) && passage >= 300 && passage <= 3000 &&
    Number.isInteger(context) && context >= passage && context <= 12000;
  const reindex = passage !== initialPassage;
  const changed = reindex || context !== initialContext;
  return { values, setValues, valid, reindex, changed, patch: changed ? { passage_chars: passage, context_chars: context } : {} };
}
