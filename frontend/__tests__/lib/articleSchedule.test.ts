import { describe, expect, it } from "vitest";
import {
  LATE_AFTER_MS,
  articleGate,
  heldTimesText,
  isSameTime,
  lostTimeText,
  timeState,
} from "@/lib/articleSchedule";

const NOW = new Date(2026, 5, 17, 12, 0).getTime();
const at = (day: number, hour = 9) => new Date(2026, 5, day, hour, 0).toISOString();

describe("articleGate", () => {
  it.each([
    ["pending_approval", "needs_review"],
    ["rejected", "rejected"],
    ["approved", "free"],
    ["published", "free"],
    ["partially_published", "free"],
    ["failed", "free"],
    [null, "free"],
    [undefined, "unknown"],
  ] as const)("reads a Campaign that is %s as %s", (campaign_status, gate) => {
    expect(articleGate({ campaign_id: "c1", campaign_status })).toBe(gate);
  });

  it("is free without a Campaign, whatever else is missing", () => {
    expect(articleGate({ campaign_id: null, campaign_status: undefined })).toBe("free");
  });
});

describe("timeState", () => {
  it("tells ahead, due and late apart", () => {
    const from = (ms: number) => new Date(NOW + ms).toISOString();
    expect(timeState(from(1), NOW)).toBe("ahead");
    expect(timeState(from(0), NOW)).toBe("due");
    expect(timeState(from(-LATE_AFTER_MS), NOW)).toBe("due");
    expect(timeState(from(-LATE_AFTER_MS - 1), NOW)).toBe("late");
    expect(timeState(null, NOW)).toBeNull();
    expect(timeState("soon", NOW)).toBeNull();
  });

  it("reads a naive server time as UTC", () => {
    expect(timeState("2026-06-17T12:00:01", Date.UTC(2026, 5, 17, 12))).toBe("ahead");
  });
});

describe("lostTimeText", () => {
  it.each(["time_passed", "campaign_rejected", "blog_removed", "empty"])("gives one reason for %s, on both pages", (r) => {
    for (const subject of ["article", "campaign"] as const) {
      expect(lostTimeText(r, subject)).toBeTruthy();
      expect(lostTimeText(r, subject)).not.toMatch(/—|--|draft/i);
    }
  });

  it("says nothing when it was done by hand, when nothing was lost, or for a word it does not know", () => {
    for (const reason of ["by_hand", null, undefined, "", "toString", "new_reason"]) {
      expect(lostTimeText(reason, "article")).toBeNull();
    }
  });
});

describe("isSameTime", () => {
  it("compares moments, not text", () => {
    expect(isSameTime("2026-06-18T09:00:00", "2026-06-18T09:00:00.000Z")).toBe(true);
    expect(isSameTime("2026-06-18T09:00:00", "2026-06-18T09:01:00")).toBe(false);
    expect(isSameTime(null, null)).toBe(false);
  });
});

describe("heldTimesText", () => {
  it("keeps one time that is ahead, and never promises to publish a passed one", () => {
    expect(heldTimesText({ postsAt: at(18), blogAt: at(18) }, NOW)).toBe(
      "It stays scheduled for Thu 18 Jun 2026, 9:00 AM, but will not go out until you approve it.",
    );
    expect(heldTimesText({ postsAt: at(16), blogAt: null }, NOW)).toBe(
      "Its time, Tue 16 Jun 2026, 9:00 AM, has passed. Approving now does not publish it: choose a new time after you approve.",
    );
  });

  it("names the Blog when only the Blog has a time", () => {
    expect(heldTimesText({ postsAt: null, blogAt: at(18) }, NOW)).toMatch(/^The Blog stays scheduled for Thu 18 Jun/);
    expect(heldTimesText({ postsAt: null, blogAt: at(16) }, NOW)).toMatch(/^The Blog's time, Tue 16 Jun .* has passed/);
  });

  it("gives both times when they differ, and says which one was missed", () => {
    expect(heldTimesText({ postsAt: at(18), blogAt: at(19) }, NOW)).toBe(
      "The posts stay scheduled for Thu 18 Jun 2026, 9:00 AM. The Blog stays scheduled for Fri 19 Jun 2026, 9:00 AM. Nothing goes out until you approve.",
    );
    expect(heldTimesText({ postsAt: at(18), blogAt: at(16) }, NOW)).toContain(
      "The Blog missed the time, Tue 16 Jun 2026, 9:00 AM: approving does not publish it",
    );
    expect(heldTimesText({ postsAt: at(15), blogAt: at(16) }, NOW)).toMatch(/^Both times have passed\. Approving now does not publish/);
  });

  it("names only the first of several times", () => {
    expect(heldTimesText({ postsAt: at(19), blogAt: at(18), several: true }, NOW)).toBe(
      "Everything keeps its time, the first Thu 18 Jun 2026, 9:00 AM. Nothing goes out until you approve.",
    );
    expect(heldTimesText({ postsAt: at(16), blogAt: null, several: true }, NOW)).toBe(
      "Its first time, Tue 16 Jun 2026, 9:00 AM, has passed. Approving does not publish what is late: choose a new time for it after you approve.",
    );
  });

  it("says nothing without a time", () => {
    expect(heldTimesText({ postsAt: null, blogAt: null }, NOW)).toBeNull();
  });
});
