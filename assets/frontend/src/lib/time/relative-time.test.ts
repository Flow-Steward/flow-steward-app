import { formatRelativeTime } from "@/lib/time/relative-time";

describe("formatRelativeTime", () => {
  const now = Date.parse("2026-12-15T12:00:00Z");

  it("reads a past time in the reader's language", () => {
    expect(formatRelativeTime("2026-12-15T11:55:00Z", "en", now)).toBe("5 minutes ago");
    expect(formatRelativeTime("2026-12-14T12:00:00Z", "en", now)).toBe("yesterday");
    expect(formatRelativeTime("2026-12-15T12:00:00Z", "en", now)).toBe("now");
    expect(formatRelativeTime("2026-12-15T11:55:00Z", "lt", now)).toBe("prieš 5 minutes");
  });

  it("answers nothing for an unreadable time", () => {
    expect(formatRelativeTime("", "en", now)).toBe("");
    expect(formatRelativeTime("not a date", "en", now)).toBe("");
    expect(formatRelativeTime(undefined, "en", now)).toBe("");
  });
});
