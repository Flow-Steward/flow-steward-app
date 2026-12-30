import { useState } from "react";

import type { KnowledgeBase } from "@/pages/knowledge-base/api";

type Access = { read: boolean; update: boolean; only: boolean };

/** What the settings of a base say about workflows, and the part of the request that saves it. */
export function useWorkflowAccess(base?: KnowledgeBase) {
  const saved: Access = { read: Boolean(base?.workflow_read), update: Boolean(base?.workflow_update), only: Boolean(base?.workflow_only) };
  // Until somebody chooses, the form shows what is saved, also when a colleague changed it.
  const [chosen, setChosen] = useState<Access | null>(null);
  const access = chosen ?? saved;
  const changed = access.read !== saved.read || access.update !== saved.update || access.only !== saved.only;
  return { access, choose: (next: Partial<Access>) => setChosen({ ...access, ...next }), patch: changed ? { workflow_access: access } : {} };
}
