
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { trimRepeatedEnd } from "@/lib/utils/string-normalization";
import type { KnowledgeNames } from "@/pages/knowledge-base/crumb-names";

export type ShellBreadcrumb = { label: string; to?: string };

const OPAQUE_SEGMENT = /^(?:\d+|[0-9a-f]{8}-[0-9a-f-]{27,})$/i;



function getExactChildRouteLabels(t: I18nContextValue["t"] = fallbackContext.t) {
  return new Map([
  ["/registry/workflows/import", t("react.workflows.import_breadcrumb", "Import")],
  ["/settings/account", t("auth.login.account_label", "Account")],
  ["/settings/general", t("registry.workflow_detail.settings.general", "General")],
  ["/settings/notifications", t("settings.tab.notifications", "Notifications")],
  ["/settings/providers", t("settings.tab.model_providers", "Chat Models")],
  ["/settings/knowledge-base", t("react.knowledge.title", "Knowledge Base")],
  ["/settings/retention", t("settings.retention.title", "Retention")],
  ["/settings/security", t("account.security.title", "Security")],
  ["/settings/service-accounts", t("react.shared.service_accounts", "Service Accounts")],
  ["/settings/users", t("react.shared.users", "Users")],
]);
}

// A segment whose name only means something inside one section.


function getSectionSegmentLabels(t: I18nContextValue["t"] = fallbackContext.t) {
  return new Map([
  ["/registry/workflows", new Map([
    ["projects", t("shell.nav.projects", "Projects")],
    ["builder", t("react.workflows.builder_title", "Builder")],
  ])],
  ["/knowledge", new Map([
    ["new", t("react.knowledge.new_card", "New card")],
    ["edit", t("react.knowledge.edit", "Edit")],
    ["history", t("react.knowledge.history", "History")],
    ["import", t("react.knowledge.import", "Import")],
    ["types", t("react.knowledge.types", "Entity types")],
    ["taxonomies", t("react.knowledge.taxonomies", "Taxonomies")],
    ["review", t("react.knowledge.status_submitted", "Waiting for review")],
    ["unanswered", t("react.knowledge.unanswered_title", "Unanswered questions")],
    ["files", t("react.knowledge.documents", "Documents")],
    ["types/new", t("react.knowledge.new_type", "New type")],
    ["sites", t("react.knowledge.sites", "Websites")],
    ["relation-kinds", t("react.knowledge.relation_kinds", "Kinds of links")],
    ["relation-kinds/new", t("react.knowledge.new_relation_kind", "New kind of link")],
    ["relation-kinds/*", t("react.knowledge.relation_kind_one", "Kind of link")],
    // "*" stands for an identifier.
    ["*", t("react.knowledge.base", "Knowledge base")],
    ["cards/*", t("react.knowledge.card", "Card")],
    ["drafts/*", t("react.knowledge.draft", "Draft")],
    ["types/*", t("react.knowledge.entity_type", "Type")],
  ])],
]);
}
/** An extension's workflow id, `extension.<install uuid>.<workflow id>`: the workflow id names it. */
const EXTENSION_WORKFLOW_ID = /^extension\.[0-9a-f]{8}-[0-9a-f-]{27,}\.(.+)$/i;

function humanize(value: string, t: I18nContextValue["t"]) {
  let decoded: string;
  try {
    decoded = decodeURIComponent(value);
  } catch {
    return t("react.shared.current_page", "Current page");
  }
  decoded = EXTENSION_WORKFLOW_ID.exec(decoded)?.[1] ?? decoded;
  const text = decoded.replaceAll(/[-_]+/g, " ").trim();
  return text
    ? `${text[0]?.toUpperCase() ?? ""}${text.slice(1)}`
    : t("react.shared.current_page", "Current page");
}

function singular(label: string) {
  if (label.endsWith("ies")) {
    return `${label.slice(0, -3)}y`;
  }
  return label.endsWith("s") ? label.slice(0, -1) : label;
}

/** The screens under /knowledge that belong to no base. */
const OUTSIDE_BASES = new Set(["sites", "relation-kinds", "taxonomies", "types", "review", "unanswered"]);

/**
 * A page inside a knowledge base leads back to the base, and a page about one
 * card or type to that card or to the list of types. A name that has not
 * arrived yet is the general word.
 */
function knowledgeBreadcrumbs(tail: readonly string[], names: KnowledgeNames, t: I18nContextValue["t"]): ShellBreadcrumb[] {
  const labels = getSectionSegmentLabels(t).get("/knowledge");
  const word = (key: string) => labels?.get(key) ?? humanize(key, t);
  const [baseId, part, itemId, action] = tail;
  const path = (...segments: string[]) => ["/knowledge", baseId, ...segments].join("/");
  const crumbs: ShellBreadcrumb[] = [{ label: names.base || word("*"), to: path() }];
  if (part === "types") crumbs.push({ label: word("types"), to: path("types") });
  else if (part && !itemId) crumbs.push({ label: word(part), to: path(part) });
  if (part && itemId === "new") crumbs.push({ label: word(part === "types" ? "types/new" : "new"), to: path(part, itemId) });
  else if (part && itemId) crumbs.push({ label: names.item || word(`${part}/*`), to: path(part, itemId) });
  if (action) crumbs.push({ label: word(action) });
  // The last one is the page itself.
  return crumbs.map((crumb, index) => (index === crumbs.length - 1 ? { label: crumb.label } : crumb));
}

export function breadcrumbsForPath(
  pathname: string,
  routeLabels: ReadonlyMap<string, string>, t: I18nContextValue["t"] = fallbackContext.t,
  knowledgeNames: KnowledgeNames = {},
): ShellBreadcrumb[] {
  const normalized = trimRepeatedEnd(pathname, "/") || "/";
  if (knowledgeNames.item && /^\/knowledge\/(?:[^/]+\/)?taxonomies$/.test(normalized)) {
    return [
      { label: routeLabels.get("/knowledge") ?? t("react.knowledge.title", "Knowledge Base"), to: "/knowledge" },
      { label: t("react.knowledge.taxonomies", "Taxonomies"), to: normalized },
      { label: knowledgeNames.item },
    ];
  }
  const exact = routeLabels.get(normalized);
  if (exact) return [{ label: exact }];

  const parent = [...routeLabels.keys()]
    .filter((route) => normalized.startsWith(`${route}/`))
    .sort((left, right) => right.length - left.length)[0];
  if (parent) {
    const label =
      routeLabels.get(parent) ?? humanize(parent.split("/").at(-1) ?? "", t);
    const tail = normalized.slice(parent.length + 1).split("/").filter(Boolean);
    if (parent === "/knowledge" && tail[0] && !OUTSIDE_BASES.has(tail[0])) {
      return [{ label, to: parent }, ...knowledgeBreadcrumbs(tail, knowledgeNames, t)];
    }
    const last = tail.at(-1) ?? "";
    const sectionLabels = getSectionSegmentLabels(t).get(parent);
    const known = OPAQUE_SEGMENT.test(last) ? "*" : last;
    const detailLabel =
      getExactChildRouteLabels(t).get(normalized) ??
      ((parent !== "/registry/workflows" || tail.length === 2)
        ? sectionLabels?.get([...tail.slice(-2, -1), known].join("/")) ?? sectionLabels?.get(known)
        : undefined) ??
      (OPAQUE_SEGMENT.test(last)
        ? t("react.shared.value1_details", "{value1} details", { value1: String(singular(label)) })
        : humanize(last, t));
    return [{ label, to: parent }, { label: detailLabel }];
  }

  const last = normalized.split("/").findLast(Boolean) ?? "current-page";
  return [
    { label: OPAQUE_SEGMENT.test(last) ? t("react.shared.current_page", "Current page") : humanize(last, t) },
  ];
}
