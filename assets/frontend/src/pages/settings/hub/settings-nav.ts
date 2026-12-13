import type { I18nContextValue } from "@/lib/i18n/context";

/** The Settings hub navigation groups, in the order the hub shows them. */
export const SETTINGS_GROUP_KEYS = [
  "general",
  "people_access",
  "ai",
  "workflows",
  "data_secrets",
  "installation",
  "other",
] as const;

export type SettingsGroupKey = (typeof SETTINGS_GROUP_KEYS)[number];

/** The built-in items of each group, in their order. Module pages follow them. */
const CORE_GROUP_ITEMS: Record<SettingsGroupKey, readonly string[]> = {
  general: ["general", "notifications", "email"],
  people_access: ["users", "security"],
  ai: ["model_providers", "providers"],
  workflows: ["retention"],
  data_secrets: ["secret_storage", "service_accounts"],
  installation: [],
  other: [],
};

export const USERS_ITEM_KEY = "users";
export const USERS_ITEM_PATH = "/settings/users";

export type SettingsNavEntry = {
  /** The declared group of a module page; built-in pages ignore it. */
  group?: string;
  pageKey: string;
  path: string;
  title: string;
};

export type SettingsNavItem<T extends SettingsNavEntry> = {
  key: string;
  path: string;
  title: string;
  /** The hub page drawn for this item; absent for an item that leaves the hub. */
  tab?: T;
};

export type SettingsNavGroup<T extends SettingsNavEntry> = {
  key: SettingsGroupKey;
  title: string;
  items: Array<SettingsNavItem<T>>;
};

function groupTitle(key: SettingsGroupKey, t: I18nContextValue["t"]): string {
  switch (key) {
    case "general":
      return t("react.settings.group.general", "General");
    case "people_access":
      return t("react.settings.group.people_access", "People & access");
    case "ai":
      return t("react.settings.group.ai", "AI");
    case "workflows":
      return t("react.settings.group.workflows", "Workflows");
    case "data_secrets":
      return t("react.settings.group.data_secrets", "Data & secrets");
    case "installation":
      return t("react.settings.group.installation", "Installation");
    default:
      return t("react.settings.group.other", "Other");
  }
}

function coreGroupOf(pageKey: string): SettingsGroupKey | undefined {
  return SETTINGS_GROUP_KEYS.find((group) => CORE_GROUP_ITEMS[group].includes(pageKey));
}

function declaredGroup(value: string | undefined): SettingsGroupKey {
  const group = (value || "").trim();
  return SETTINGS_GROUP_KEYS.find((key) => key === group) ?? "other";
}

/**
 * Places the hub's pages under their groups. Built-in pages keep their fixed
 * place; a module page goes to the group it declares (an absent or unknown
 * group is "other") after the built-in items, in the order it arrives in, which
 * is its sort order. The Users item, which opens its own page, is listed only
 * when `usersItemTitle` is given. A group without items is left out.
 */
export function groupSettingsTabs<T extends SettingsNavEntry>(
  tabs: readonly T[],
  t: I18nContextValue["t"],
  usersItemTitle?: string,
): Array<SettingsNavGroup<T>> {
  const ranked: Array<{ group: SettingsGroupKey; rank: number; item: SettingsNavItem<T> }> = [];
  for (const [position, tab] of tabs.entries()) {
    const coreGroup = coreGroupOf(tab.pageKey);
    const group = coreGroup ?? declaredGroup(tab.group);
    const rank = coreGroup ? CORE_GROUP_ITEMS[coreGroup].indexOf(tab.pageKey) : 1000 + position;
    ranked.push({ group, rank, item: { key: tab.pageKey, path: tab.path, title: tab.title, tab } });
  }
  if (usersItemTitle && !tabs.some((tab) => tab.pageKey === USERS_ITEM_KEY)) {
    ranked.push({
      group: "people_access",
      rank: CORE_GROUP_ITEMS.people_access.indexOf(USERS_ITEM_KEY),
      item: { key: USERS_ITEM_KEY, path: USERS_ITEM_PATH, title: usersItemTitle },
    });
  }
  return SETTINGS_GROUP_KEYS.map((key) => ({
    key,
    title: groupTitle(key, t),
    items: ranked
      .filter((entry) => entry.group === key)
      .sort((left, right) => left.rank - right.rank)
      .map((entry) => entry.item),
  })).filter((group) => group.items.length > 0);
}
