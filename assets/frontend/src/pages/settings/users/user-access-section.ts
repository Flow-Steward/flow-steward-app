import type { AuthSession } from "@/lib/auth/AuthProvider";
import { userAccessExtension } from "@/lib/auth/module-settings-metadata";
import { normalizeChoiceGridSurface, type ChoiceGridSurface } from "@/pages/settings/hub/choice-grid";


/**
 * The access block a module contributes to the person's page (ADR 0085, amendment
 * 2026-12-23), or null without one.
 *
 * A module names a page for a person's access in `user_access.access_page_path`. When
 * that page is a `choice_grid` opening the person from its address (`item_from_query`),
 * Core embeds its grids below the User block of its own page, and the module page's
 * own address forwards there. Core names no module: any provider of the contract
 * contributes the block the same way.
 */
export type UserAccessSection = { pagePath: string; surface: ChoiceGridSurface };

function samePath(left: unknown, right: string): boolean {
  return typeof left === "string" && left.replace(/\/+$/, "") === right.replace(/\/+$/, "");
}

export function userAccessSection(session: AuthSession | null | undefined): UserAccessSection | null {
  if (!session) return null;
  const pagePath = userAccessExtension(session.settings_pages ?? [])?.accessPagePath ?? "";
  if (!pagePath) return null;
  const pages = [...(session.registered_pages ?? []), ...(session.settings_pages ?? [])];
  for (const page of pages) {
    if (!samePath(page.path, pagePath)) continue;
    const surface = normalizeChoiceGridSurface(page.control_surface);
    if (surface?.grids.length && surface.grids.every((grid) => grid.itemFromQuery)) {
      return { pagePath, surface };
    }
  }
  return null;
}
