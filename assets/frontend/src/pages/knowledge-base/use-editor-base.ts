import { useQuery } from "@tanstack/react-query";

import { usePermissions } from "@/lib/auth/permissions";
import { fetchBase, fetchBases } from "@/pages/knowledge-base/api";

/** The base and the people an editor needs; people only for an administrator. */
export function useEditorBase(baseId: string) {
  const manager = usePermissions().has("knowledge.manage");
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const bases = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases(), enabled: manager });
  return { base: base.data, people: bases.data?.people ?? [], error: base.error, pending: base.isPending || (manager && bases.isPending) };
}
