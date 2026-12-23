import { projectTabsFor } from "@/pages/projects/detail/project-tabs";
import type { ProjectTabKey } from "@/pages/projects/detail/project-edit-helpers";

const ALL: Array<{ key: ProjectTabKey; label: string }> = [
  "overview", "workflows", "data-connections", "policy", "integrations", "notifications", "connections", "datasets", "history",
].map((key) => ({ key: key as ProjectTabKey, label: key }));

function keys(options: Partial<Parameters<typeof projectTabsFor>[1]>) {
  return projectTabsFor(ALL, {
    isAdmin: false,
    canMutate: false,
    ownPermissions: new Set(),
    placePermissions: new Set(),
    secretsLabel: "Secrets",
    ...options,
  }).map((tab) => tab.key);
}

describe("the project page's tabs (ADR 0076 §8c)", () => {
  it("keeps every tab for the administrator", () => {
    expect(keys({ isAdmin: true, placePermissions: new Set(["secrets.read"]) })).toEqual(ALL.map((tab) => tab.key));
  });

  it("adds the project's secrets before History for an editor of the project", () => {
    expect(keys({ canMutate: true, placePermissions: new Set(["secrets.read"]) })).toEqual([
      "overview", "workflows", "data-connections", "policy", "integrations", "notifications", "connections", "datasets", "secrets", "history",
    ]);
  });

  it("shows a reader only the tabs their role in the project lets them use", () => {
    expect(keys({ placePermissions: new Set(["projects.read", "notify.read", "secrets.read"]) })).toEqual([
      "overview", "notifications", "secrets", "history",
    ]);
    expect(keys({ placePermissions: new Set(["notify.dispatch"]) })).toEqual(["notifications"]);
  });

  it("shows the workflows' secrets with a right to bind them", () => {
    expect(keys({ placePermissions: new Set(["secrets.project.manage", "secrets.read"]) })).toEqual(["workflows", "secrets"]);
    expect(keys({ ownPermissions: new Set(["secrets.bind"]) })).toEqual(["workflows"]);
  });
});
