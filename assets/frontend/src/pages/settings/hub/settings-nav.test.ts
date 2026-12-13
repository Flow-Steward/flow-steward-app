import { fallbackContext } from "@/lib/i18n/context";
import { groupSettingsTabs, type SettingsNavEntry } from "@/pages/settings/hub/settings-nav";

const t = fallbackContext.t;

function entry(pageKey: string, group?: string): SettingsNavEntry {
  return { group, pageKey, path: `/settings/${pageKey}`, title: pageKey };
}

function summary(groups: ReturnType<typeof groupSettingsTabs>) {
  return groups.map((group) => [group.key, group.items.map((item) => item.key)]);
}

describe("groupSettingsTabs", () => {
  it("keeps built-in pages in their fixed places whatever group they arrive with", () => {
    const groups = groupSettingsTabs(
      [entry("security", "other"), entry("email"), entry("general", "installation"), entry("providers"), entry("notifications")],
      t,
    );

    expect(summary(groups)).toEqual([
      ["general", ["general", "notifications", "email"]],
      ["people_access", ["security"]],
      ["ai", ["providers"]],
    ]);
  });

  it("puts module pages after the built-in ones, in the order they arrive", () => {
    const groups = groupSettingsTabs(
      [entry("retention"), entry("module_b", "workflows"), entry("module_a", "workflows")],
      t,
    );

    expect(summary(groups)).toEqual([["workflows", ["retention", "module_b", "module_a"]]]);
  });

  it("lists a page with no or an unknown group under Other, last", () => {
    const groups = groupSettingsTabs(
      [entry("module_none"), entry("module_unknown", "licensing"), entry("module_blank", " "), entry("module_data", "data_secrets")],
      t,
    );

    expect(summary(groups)).toEqual([
      ["data_secrets", ["module_data"]],
      ["other", ["module_none", "module_unknown", "module_blank"]],
    ]);
    expect(groups.at(-1)?.title).toBe("Other");
  });

  it("leaves out groups without items", () => {
    expect(groupSettingsTabs([], t)).toEqual([]);
    expect(summary(groupSettingsTabs([entry("module_x", "installation")], t))).toEqual([["installation", ["module_x"]]]);
  });

  it("adds the Users item first in People & access only when it is given a title", () => {
    expect(summary(groupSettingsTabs([entry("security")], t))).toEqual([["people_access", ["security"]]]);

    const groups = groupSettingsTabs([entry("module_roles", "people_access"), entry("security")], t, "Users");
    expect(groups).toHaveLength(1);
    expect(groups[0]?.title).toBe("People & access");
    expect(groups[0]?.items.map((item) => [item.key, item.path, Boolean(item.tab)])).toEqual([
      ["users", "/settings/users", false],
      ["security", "/settings/security", true],
      ["module_roles", "/settings/module_roles", true],
    ]);
  });

  it("translates the group headings", () => {
    const messages: Record<string, string> = { "react.settings.group.people_access": "Žmonės ir prieiga" };
    const groups = groupSettingsTabs([entry("security")], (key, text = "") => messages[key] || text);

    expect(groups[0]?.title).toBe("Žmonės ir prieiga");
  });
});
