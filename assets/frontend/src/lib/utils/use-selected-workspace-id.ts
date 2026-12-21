import { useEffect, useState } from "react";

import {
  normalizeWorkspaceId,
  readStoredWorkspaceId,
  WORKSPACE_SELECTED_EVENT,
} from "@/lib/utils/workspace-selection";

/** The workspace the session is pointed at, following the switcher. */
export function useSelectedWorkspaceId(): string {
  const [workspaceId, setWorkspaceId] = useState(readStoredWorkspaceId);
  useEffect(() => {
    const onWorkspaceSelected = (event: Event) => {
      const detail = (event as CustomEvent<{ workspaceId?: string }>).detail;
      setWorkspaceId(normalizeWorkspaceId(detail?.workspaceId));
    };
    globalThis.addEventListener(WORKSPACE_SELECTED_EVENT, onWorkspaceSelected);
    return () => globalThis.removeEventListener(WORKSPACE_SELECTED_EVENT, onWorkspaceSelected);
  }, []);
  return workspaceId;
}
