import { describe, it, expect } from "vitest";
import { asUtcDate } from "@/lib/utcDate";

describe("asUtcDate", () => {
  it("reads a naive server datetime as UTC", () => {
    expect(asUtcDate("2026-12-07T09:00:00").toISOString()).toBe("2026-12-07T09:00:00.000Z");
  });

  it("keeps fractional seconds", () => {
    expect(asUtcDate("2026-12-07T09:00:00.123456").getTime()).toBe(Date.UTC(2026, 11, 7, 9, 0, 0, 123));
  });

  it("keeps a trailing Z as it is", () => {
    expect(asUtcDate("2026-12-07T09:00:00Z").toISOString()).toBe("2026-12-07T09:00:00.000Z");
  });

  it("keeps positive and negative offsets", () => {
    expect(asUtcDate("2026-12-07T09:00:00+02:00").toISOString()).toBe("2026-12-07T07:00:00.000Z");
    expect(asUtcDate("2026-12-07T09:00:00-05:00").toISOString()).toBe("2026-12-07T14:00:00.000Z");
  });

  it("differs from a local-time parse of the same naive string by the zone offset", () => {
    const naive = "2026-12-07T09:00:00";
    const local = new Date(naive);
    expect(asUtcDate(naive).getTime() - local.getTime()).toBe(-local.getTimezoneOffset() * 60_000);
  });
});

describe("asUtcDate other server forms", () => {
  it("accepts a space instead of the T", () => {
    expect(asUtcDate("2026-12-07 09:00:00").toISOString()).toBe("2026-12-07T09:00:00.000Z");
    expect(asUtcDate("2026-12-07 09:00:00+02:00").toISOString()).toBe("2026-12-07T07:00:00.000Z");
  });

  it("reads a date-only value as UTC midnight", () => {
    const d = asUtcDate("2026-12-07");
    expect(Number.isNaN(d.getTime())).toBe(false);
    expect(d.toISOString()).toBe("2026-12-07T00:00:00.000Z");
  });
});
