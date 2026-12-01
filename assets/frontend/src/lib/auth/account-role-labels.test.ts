import { isSystemRole, roleLabel, scopedAdminLabel, SYSTEM_ROLES } from "@/lib/auth/account-role-labels";

const lithuanian: Record<string, string> = {
  "react.settings.role_admin": "Administratorius",
  "react.settings.role_operator": "Operatorius",
  "react.settings.role_viewer": "Stebėtojas",
};
const t = (key: string, fallback = "") => lithuanian[key] ?? fallback;

describe("roleLabel", () => {
  it("names every system role through its translated key", () => {
    expect(SYSTEM_ROLES.map((role) => roleLabel(role, t))).toEqual(["Stebėtojas", "Operatorius", "Administratorius"]);
  });

  it("uses the English names when no translation is loaded", () => {
    expect(SYSTEM_ROLES.map((role) => roleLabel(role))).toEqual(["Viewer", "Operator", "Admin"]);
  });

  it("names the admin role with the account's own label when it has one", () => {
    const labels = { installation: "Installation administrator", account: "Company administrator", installation_account_id: "acc-root" };
    expect(roleLabel("admin", t, scopedAdminLabel(labels, "acc-1"))).toBe("Company administrator");
    expect(roleLabel("admin", t, scopedAdminLabel(labels, "acc-root"))).toBe("Installation administrator");
    expect(roleLabel("operator", t, "Company administrator")).toBe("Operatorius");
  });

  it("keeps a role that is not a system role as given", () => {
    expect(roleLabel("auditor", t)).toBe("auditor");
    expect(isSystemRole("auditor")).toBe(false);
    expect(isSystemRole(undefined)).toBe(false);
    expect(isSystemRole("viewer")).toBe(true);
  });
});
