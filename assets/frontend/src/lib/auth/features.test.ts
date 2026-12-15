import { featureState, holdsAnyEntitlement, requiredEntitlements } from "@/lib/auth/features";

type Session = Parameters<typeof featureState>[0];

describe("featureState", () => {
  const endpoint = "/api/modules/acme.reference/records";

  it("is enabled only with the flag on and an endpoint named", () => {
    expect(featureState({ feature_flags: { reference_records: true }, feature_endpoints: { reference_records: endpoint } }, "reference_records"))
      .toEqual({ enabled: true, endpoint });
  });

  const disabled: Array<[string, Session]> = [
    ["no session", null],
    ["no flag", { feature_flags: {}, feature_endpoints: { reference_records: endpoint } }],
    ["flag off", { feature_flags: { reference_records: false }, feature_endpoints: { reference_records: endpoint } }],
    ["no endpoints", { feature_flags: { reference_records: true } }],
    ["blank endpoint", { feature_flags: { reference_records: true }, feature_endpoints: { reference_records: "  " } }],
  ];
  it.each(disabled)("is disabled with %s", (_label, session) => {
    expect(featureState(session, "reference_records")).toEqual({ enabled: false, endpoint: "" });
  });
});

describe("holdsAnyEntitlement", () => {
  const flags = { "acme.base": true, "acme.extra": false };

  it("needs nothing when the page names no feature", () => {
    expect(holdsAnyEntitlement({}, undefined)).toBe(true);
    expect(holdsAnyEntitlement({}, "")).toBe(true);
    expect(holdsAnyEntitlement({}, [])).toBe(true);
  });

  it("keeps the single-feature form", () => {
    expect(holdsAnyEntitlement(flags, "Acme.Base")).toBe(true);
    expect(holdsAnyEntitlement(flags, "acme.extra")).toBe(false);
    expect(holdsAnyEntitlement(null, "acme.base")).toBe(false);
  });

  it("opens a page for any one feature of a list", () => {
    expect(holdsAnyEntitlement(flags, ["acme.extra", "acme.base"])).toBe(true);
    expect(holdsAnyEntitlement(flags, ["acme.extra", "acme.other"])).toBe(false);
  });

  it("reads names trimmed and in lower case", () => {
    expect(requiredEntitlements([" Acme.Base ", "", 3, "acme.extra"])).toEqual(["acme.base", "acme.extra"]);
  });
});
