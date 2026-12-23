import { useContext, useMemo } from "react";

import type { AuthSession } from "@/lib/auth/AuthProvider";
import { AuthContext } from "@/lib/auth/context";
import { sessionPermissions } from "@/lib/auth/permissions";

/**
 * The parts of the company's registry a role of a place can open (ADR 0076 §8c,
 * "company sections"), and the extension catalog. Their objects belong to the whole
 * company, so the key held in any place opens the section, whatever workspace is
 * selected; the server decides the same way.
 */
export type CompanySection = "agents" | "skills" | "tools" | "guardrails" | "datasets" | "extensions";

const SECTION_KEYS: Readonly<Record<CompanySection, { own: string; place: string }>> = {
  agents: { own: "registry.manage", place: "agents.manage" },
  skills: { own: "registry.manage", place: "skills.manage" },
  tools: { own: "registry.manage", place: "tools.manage" },
  guardrails: { own: "registry.manage", place: "guardrails.manage" },
  datasets: { own: "registry.manage", place: "datasets.manage" },
  extensions: { own: "settings.manage", place: "extensions.request" },
};

/** Whether the person opens this section: the administrator, or a role that holds its key. */
export function sessionOpensSection(
  session: Pick<AuthSession, "user"> | null | undefined,
  section: CompanySection,
): boolean {
  const { own, place } = SECTION_KEYS[section];
  if (sessionPermissions(session).has(own)) return true;
  const placeOnly = session?.user?.place_only_permissions;
  return Array.isArray(placeOnly) && placeOnly.some((key) => String(key).trim() === place);
}

/** {@link sessionOpensSection} for the current person; outside an AuthProvider, false. */
export function useOpensSection(section: CompanySection): boolean {
  const session = useContext(AuthContext)?.session;
  return useMemo(() => sessionOpensSection(session, section), [session, section]);
}

const SECTION_BY_ENDPOINT: Readonly<Record<string, CompanySection>> = {
  "/api/agents": "agents",
  "/api/skills": "skills",
  "/api/tools": "tools",
  "/api/guardrails": "guardrails",
};

/** Whether the person changes the registry objects of this endpoint. */
export function useChangesRegistry(endpoint: string): boolean {
  const session = useContext(AuthContext)?.session;
  return useMemo(() => {
    const section = SECTION_BY_ENDPOINT[endpoint];
    return section ? sessionOpensSection(session, section) : sessionPermissions(session).has("settings.manage");
  }, [session, endpoint]);
}
