// @vitest-environment node
import { afterAll, describe, expect, it, vi } from "vitest";

const originalZone = process.env.TZ;
afterAll(() => {
  if (originalZone === undefined) delete process.env.TZ;
  else process.env.TZ = originalZone;
});

// The server sends UTC times without a zone. Read as local time, each of these
// is off by a day for part of the world.
describe("server times away from UTC", () => {
  it.each([
    // 23:30 UTC on the 23rd is 08:30 on the 24th in Tokyo.
    ["Asia/Tokyo", "2026-12-24T01:00:00Z", "2026-12-23T23:30:00", "Last used today", "24 Dec 2026"],
    // 02:00 UTC on the 24th is 18:00 on the 23rd in Los Angeles.
    ["America/Los_Angeles", "2026-12-24T18:00:00Z", "2026-12-24T02:00:00", "Last used yesterday", "23 Dec 2026"],
  ])("in %s", async (zone, now, server, used, date) => {
    process.env.TZ = zone;
    expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe(zone);
    vi.resetModules();
    const { formatAgentDate, lastUsedText } = await import("@/lib/aiAgents");
    const { asUtcDate } = await import("@/lib/utcDate");
    expect(lastUsedText(server, new Date(now))).toBe(used);
    expect(formatAgentDate(asUtcDate(server))).toBe(date);
  });
});
