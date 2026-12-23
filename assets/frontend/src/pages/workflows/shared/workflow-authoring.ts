import { useContext, useMemo } from "react";

import { hashKey, useQuery } from "@tanstack/react-query";

import { AuthContext } from "@/lib/auth/context";
import { sessionAccessKey } from "@/lib/auth/session-state";
import { useIsAdmin } from "@/lib/auth/use-is-admin";
import { useBuildsWorkflowsInPlaces } from "@/lib/auth/workflow-authoring";
import { useSelectedWorkspaceId } from "@/lib/utils/use-selected-workspace-id";
import { fetchWorkflows } from "@/pages/workflows/shared/api";

/**
 * The query key of the workflows a role of a place lets the person change: per account,
 * selected workspace and session grants, so a switch of either, or a changed role,
 * never reuses an answer given for other grants.
 */
export function manageableWorkflowsQueryKey(accountId: string, workspaceId = "", accessKey = "") {
  return ["workflows", "manageable", accountId, workspaceId, accessKey] as const;
}

/** The ids of the listed workflows the server marks `can_manage` for the caller. */
export async function fetchManageableWorkflowIds(): Promise<ReadonlySet<string>> {
  const rows = await fetchWorkflows({ enabledOnly: false, search: "", summary: true });
  return new Set(
    (Array.isArray(rows) ? rows : [])
      .filter((row) => row?.can_manage === true)
      .map((row) => String(row.workflow_id ?? "").trim())
      .filter(Boolean),
  );
}

export type WorkflowAuthoring = {
  /** The person may build and change this workflow. */
  canAuthor: boolean;
  /** An administrator: every authoring tool, the ones a role of a place lacks too. */
  isAdmin: boolean;
  /** Still asking the server which workflows the person may change. */
  pending: boolean;
};

/**
 * Whether the current person may build and change one workflow. An administrator
 * may change every one, as before. A person who builds workflows only in their
 * places (ADR 0076 §8c) may change those the server lists with `can_manage`; for
 * them the list is read once and shared by every page that asks.
 */
export function useWorkflowAuthoring(workflowId: string | null | undefined): WorkflowAuthoring {
  const isAdmin = useIsAdmin();
  const placeAuthor = useBuildsWorkflowsInPlaces();
  const session = useContext(AuthContext)?.session;
  const accountId = session?.user?.account_id || "";
  const workspaceId = useSelectedWorkspaceId() || "";
  // The session's grants, the place-only keys included: a role changed on the server
  // reaches the session and so a new key, never a can_manage read for the old role.
  const accessKey = useMemo(
    () => `${sessionAccessKey(session)}:${hashKey([session?.user?.place_only_permissions])}`,
    [session],
  );
  const id = String(workflowId ?? "").trim();
  const query = useQuery({
    queryKey: manageableWorkflowsQueryKey(accountId, workspaceId, accessKey),
    queryFn: fetchManageableWorkflowIds,
    enabled: !isAdmin && placeAuthor && Boolean(id),
    retry: false,
    // No grace period: can_manage is read again whenever a page asks, so a permission
    // taken away is not kept for another page.
    staleTime: 0,
  });
  if (isAdmin) return { canAuthor: true, isAdmin: true, pending: false };
  if (!placeAuthor || !id) return { canAuthor: false, isAdmin: false, pending: false };
  return { canAuthor: Boolean(query.data?.has(id)), isAdmin: false, pending: query.isPending };
}
