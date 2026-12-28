import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { fetchJson } from "@/lib/http/client";
import { KnowledgeBasePage } from "@/pages/knowledge-base/base-page";
import { KnowledgeCardEditorPage } from "@/pages/knowledge-base/card-editor";
import { KnowledgeCardPage } from "@/pages/knowledge-base/card-page";
import { KnowledgeCatalogPage } from "@/pages/knowledge-base/catalog";
import { KnowledgeDraftPage } from "@/pages/knowledge-base/draft-page";
import { KnowledgeFilesPage } from "@/pages/knowledge-base/files-page";
import { KnowledgeHistoryPage } from "@/pages/knowledge-base/history-page";
import { KnowledgeRelationKindEditorPage } from "@/pages/knowledge-base/relation-kind-editor";
import { KnowledgeRelationKindsPage } from "@/pages/knowledge-base/relation-kinds";
import { KnowledgeSitesPage } from "@/pages/knowledge-base/sites";
import { KnowledgeSystemImportPage } from "@/pages/knowledge-base/system-import";
import { KnowledgeTypeEditorPage } from "@/pages/knowledge-base/type-editor";
import { KnowledgeManagementPage } from "@/pages/knowledge-base/management";
import { sessionUser, type SystemRole } from "@/test/role-permissions";

/** The knowledge pages in a router over an application that answers what a test names.
 * The test file itself mocks `@/lib/http/client`. */
const ROOT = "/api/knowledge-bases";
const builtIn = (kind: string, name: string, reverse = "") => ({ kind, name, reverse_name: reverse, meaning: name, from_types: [], to_types: [], built_in: true, hidden: false, revision: 0 });
export const kinds = [builtIn("applies_to", "Applies to", "Has a condition"), builtIn("part_of", "Part of", "Has a part"), builtIn("contradicts", "Contradicts"), builtIn("related", "Related")];
export const base = {
  id: "b1",
  name: "Services",
  description: "",
  language: "en",
  audience: "all_employees",
  status: "active",
  read_only: false,
  workflow_read: false,
  workflow_update: false,
  owner_name: "Rasa",
  card_count: 1,
  updated_at: "2026-12-22T09:00:00Z",
  categories: [],
  more_categories: 0,
  tags: [],
  more_tags: 0,
  types: [],
  relation_kinds: kinds,
  kind: "general",
  belongs_to: "company",
  place_id: null,
  place_name: "",
};
export const content = {
  title: "Stay with a dog",
  description: "Dogs are welcome.\nThe fee is 15 EUR per night.",
  sources: [{ title: "Price list 2027", url: "https://example.com/prices" }],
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
export const card = {
  ...content,
  status: "current",
  base_id: "b1",
  base_name: "Services",
  card_id: "c1",
  card_key: "stay-with-a-dog",
  revision: 2,
  current_revision: 2,
  owner_name: "Rasa",
  published_at: "2026-12-22T09:00:00Z",
  notices: [],
  relations: [{ relation: "contradicts", card_id: "c2", base_id: "b1", base_name: "Services", title: "No animals", path: "/knowledge/b1/cards/c2" }],
};
export const revision = (number: number, current: boolean, description = content.description) => ({
  revision: number,
  current,
  author: "Rasa",
  published_by: "Rasa",
  published_at: "2026-12-22T09:00:00Z",
  arrived_via: "web",
  content: { ...content, description },
});
export const history = (...revisions: ReturnType<typeof revision>[]) => ({
  card_id: "c1",
  card_key: "stay-with-a-dog",
  published_revision: revisions.find((row) => row.current)?.revision ?? null,
  owner_user_id: null,
  revisions,
});
export const basesView = (canManage: boolean, bases: object[] = [base]) => ({
  bases,
  people: canManage ? [{ id: "u1", name: "Rasa", username: "rasa", role: "admin" }] : [],
  places: { workspace: [{ id: "w1", name: "Support" }], project: [{ id: "p1", name: "Shop", workspace_id: "w1" }] },
  search: { state: "off", waiting: 0, languages: ["en", "lt"], can_manage: canManage },
});

type Reply = unknown | ((body: Record<string, unknown>) => unknown);

/** Answers by "METHOD path"; anything the test did not name fails loudly. */
export function serve(replies: Record<string, Reply>) {
  vi.mocked(fetchJson).mockImplementation(async (url, init) => {
    const asked = `${init?.method ?? "GET"} ${String(url).replace(ROOT, "")}`;
    // A test that is not about pages names a list without its first page.
    const key = asked in replies ? asked : asked.replace(/[?&]limit=20&(page=1|after=0)$/, "");
    // The type editor offers the taxonomies of every base: here, those of the one that is open.
    const only = key === "GET /structure" && !(key in replies) && "GET /b1" in replies;
    if (!only && !(key in replies)) throw new Error(`Unexpected request: ${key}`);
    if (only) {
      const reply = replies["GET /b1"];
      const opened = await (typeof reply === "function" ? reply({}) : reply);
      return { bases: [{ taxonomy: { revision: 0, groups: [], tags: [] }, ...opened }] };
    }
    const reply = replies[key];
    return typeof reply === "function" ? reply(init?.body ? JSON.parse(String(init.body)) : {}) : reply;
  });
}

export const sent = (method: string, path: string) =>
  vi.mocked(fetchJson).mock.calls
    .filter(([url, init]) => url === `${ROOT}${path}` && init?.method === method)
    .map(([, init]) => (init?.body ? JSON.parse(String(init.body)) : undefined));

export function open(path: string, role: SystemRole, state?: unknown, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  const auth = {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    session: { authenticated: true, roles: [role], user: sessionUser(role) } as AuthContextValue["session"],
    status: "authenticated",
  } as AuthContextValue;
  const router = createMemoryRouter(
    [
      { path: "/knowledge", element: <KnowledgeCatalogPage /> },
      { path: "/knowledge/sites", element: <KnowledgeSitesPage /> },
      { path: "/knowledge/relation-kinds", element: <KnowledgeRelationKindsPage /> },
      { path: "/knowledge/relation-kinds/new", element: <KnowledgeRelationKindEditorPage /> },
      { path: "/knowledge/relation-kinds/:kindId", element: <KnowledgeRelationKindEditorPage /> },
      { path: "/knowledge/:baseId", element: <KnowledgeBasePage /> },
      { path: "/knowledge/:baseId/import", element: <KnowledgeSystemImportPage /> },
      { path: "/knowledge/review", element: <KnowledgeManagementPage section="review" /> },
      { path: "/knowledge/unanswered", element: <KnowledgeManagementPage section="unanswered" /> },
      { path: "/knowledge/types", element: <KnowledgeManagementPage section="types" /> },
      { path: "/knowledge/taxonomies", element: <KnowledgeManagementPage section="taxonomies" /> },
      { path: "/knowledge/:baseId/types", element: <KnowledgeManagementPage section="types" /> },
      { path: "/knowledge/:baseId/taxonomies", element: <KnowledgeManagementPage section="taxonomies" /> },
      { path: "/knowledge/:baseId/files", element: <KnowledgeFilesPage /> },
      { path: "/knowledge/:baseId/types/new", element: <KnowledgeTypeEditorPage /> },
      { path: "/knowledge/:baseId/types/:typeId", element: <KnowledgeTypeEditorPage /> },
      { path: "/knowledge/:baseId/cards/new", element: <KnowledgeCardEditorPage /> },
      { path: "/knowledge/:baseId/cards/:cardId", element: <KnowledgeCardPage /> },
      { path: "/knowledge/:baseId/cards/:cardId/edit", element: <KnowledgeCardEditorPage /> },
      { path: "/knowledge/:baseId/cards/:cardId/history", element: <KnowledgeHistoryPage /> },
      { path: "/knowledge/:baseId/drafts/:draftId", element: <KnowledgeDraftPage /> },
    ],
    { initialEntries: [state ? { pathname: path, state } : path] },
  );
  render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
  return router;
}
