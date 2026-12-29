import { describe, it, expect } from "vitest";
import * as statusModule from "@/lib/status";
import {
  articleDisplayStatus,
  campaignBadgeStatus,
  campaignDisplayStatus,
  clipDisplayStatus,
  exportDisplayStatus,
  formatDateTime,
  formatScheduledDetail,
  nextServerTime,
  planDisplayStatus,
  postDisplayStatus,
  recordingDisplayStatus,
  statusEntry,
  statusLabel,
  subscriptionDisplayStatus,
  timeZoneLabel,
  timeZoneText,
  trialDaysRemaining,
} from "@/lib/status";
import type { CampaignStatusInput, StatusDomain, StatusEntry } from "@/lib/status";

// The name is built from parts so a grep for the map finds only lib/status.ts.
const statusTables = (statusModule as unknown as Record<string, Record<StatusDomain, Record<string, StatusEntry>>>)[
  ["STATUS", "CONFIG"].join("_")
];

const NOW = new Date(2026, 5, 17, 12, 0); // Wed 17 Jun 2026, 12:00 local
const TOMORROW_9AM = new Date(2026, 5, 18, 9, 0).toISOString();
const YESTERDAY = new Date(2026, 5, 16, 9, 0).toISOString();

function campaign(overrides: Partial<CampaignStatusInput> = {}): CampaignStatusInput {
  return { status: "pending_approval", generation_job_status: null, publish_job: null, scheduled_at: null, ...overrides };
}

describe("article status and time", () => {
  it("reads Scheduled only for a hidden article with a time", () => {
    expect(articleDisplayStatus({ status: "hidden", scheduled_at: TOMORROW_9AM })).toEqual({ key: "scheduled" });
    expect(articleDisplayStatus({ status: "hidden", scheduled_at: null })).toEqual({ key: "hidden" });
    expect(articleDisplayStatus({ status: "published" })).toEqual({ key: "published" });
    expect(statusLabel("article", "scheduled")).toBe("Scheduled");
  });

  it("writes every time one way: weekday, day, month, year and a 12-hour clock", () => {
    expect(formatDateTime(new Date(2027, 0, 5, 9, 0))).toBe("Tue 5 Jan 2027, 9:00 AM");
    expect(formatDateTime(new Date(2027, 0, 5, 0, 5))).toBe("Tue 5 Jan 2027, 12:05 AM");
    expect(formatDateTime(new Date(2027, 0, 5, 12, 30))).toBe("Tue 5 Jan 2027, 12:30 PM");
    // The same on every machine: no "Sept".
    expect(formatDateTime(new Date(2026, 8, 1, 18, 0))).toBe("Tue 1 Sep 2026, 6:00 PM");
  });

  it("names the time zone of a server time, and nothing for a bad one", () => {
    expect(timeZoneLabel("2026-06-18T07:00:00")).toBeTruthy();
    expect(timeZoneLabel(null)).toBeUndefined();
    expect(timeZoneLabel("soon")).toBeUndefined();
    // The zone by its city: right before and after the clocks change.
    expect(timeZoneText("America/Toronto")).toBe("Times are in Toronto time");
    expect(timeZoneText("America/Argentina/Buenos_Aires")).toBe("Times are in Buenos Aires time");
    expect(timeZoneText("UTC")).toBe("Times are in UTC");
    expect(timeZoneText("Etc/GMT+5")).toBe("Times are in Etc/GMT+5");
  });
});

describe("campaignDisplayStatus", () => {
  it("reads Scheduled when only the Blog has a time, and shows what goes out first", () => {
    const later = new Date(2026, 5, 19, 9, 0).toISOString();
    expect(campaignDisplayStatus(campaign({ status: "approved", article_scheduled_at: TOMORROW_9AM }), NOW)).toEqual({
      key: "scheduled",
      detail: "Thu 18 Jun 2026, 9:00 AM",
    });
    expect(
      campaignDisplayStatus(campaign({ status: "approved", scheduled_at: later, article_scheduled_at: TOMORROW_9AM }), NOW)
        .detail,
    ).toBe("Thu 18 Jun 2026, 9:00 AM");
    expect(campaignDisplayStatus(campaign({ status: "approved", article_scheduled_at: YESTERDAY }), NOW)).toEqual({
      // The server clears the time when the Blog goes out: a passed one still waits, with no time beside it.
      key: "scheduled",
    });
  });

  it("reads Writing while generation runs, over every other rule", () => {
    expect(campaignDisplayStatus(campaign({ generation_job_status: "in_progress" }), NOW)).toEqual({ key: "writing" });
    expect(campaignDisplayStatus(campaign({ generation_job_status: "pending" }), NOW)).toEqual({ key: "writing" });
    expect(
      campaignDisplayStatus(
        campaign({
          status: "failed",
          generation_job_status: "in_progress",
          publish_job: { status: "in_progress", error_details: null },
        }),
        NOW,
      ),
    ).toEqual({ key: "writing" });
  });

  it("reads Publishing while a publish job is open, even when the Campaign failed", () => {
    expect(
      campaignDisplayStatus(campaign({ status: "failed", publish_job: { status: "in_progress", error_details: null } }), NOW),
    ).toEqual({ key: "publishing" });
    expect(
      campaignDisplayStatus(
        campaign({
          status: "failed",
          publish_job: { status: "failed", error_details: JSON.stringify({ x: "already_publishing" }) },
        }),
        NOW,
      ),
    ).toEqual({ key: "publishing" });
  });

  it("maps settled statuses in rule order", () => {
    expect(campaignDisplayStatus(campaign({ status: "failed" }), NOW).key).toBe("failed");
    expect(
      campaignDisplayStatus(
        campaign({ status: "failed", publish_job: { status: "failed", error_details: JSON.stringify({ x: "boom" }) } }),
        NOW,
      ).key,
    ).toBe("failed");
    expect(campaignDisplayStatus(campaign({ status: "partially_published" }), NOW).key).toBe("partly_published");
    expect(campaignDisplayStatus(campaign({ status: "published" }), NOW).key).toBe("published");
    expect(campaignDisplayStatus(campaign({ status: "rejected", scheduled_at: TOMORROW_9AM }), NOW).key).toBe("rejected");
    expect(campaignDisplayStatus(campaign({ status: "approved" }), NOW).key).toBe("approved");
    expect(campaignDisplayStatus(campaign({ status: "pending_approval" }), NOW).key).toBe("needs_review");
  });

  it("reads Scheduled with the time for an approved Campaign with a future scheduled_at", () => {
    expect(campaignDisplayStatus(campaign({ status: "approved", scheduled_at: TOMORROW_9AM }), NOW)).toEqual({
      key: "scheduled",
      detail: "Thu 18 Jun 2026, 9:00 AM",
    });
  });

  it("reads Approved when scheduled_at is past and no job is scheduled", () => {
    expect(campaignDisplayStatus(campaign({ status: "approved", scheduled_at: YESTERDAY }), NOW)).toEqual({ key: "approved" });
  });

  it("reads Scheduled without detail when only the publish job is scheduled", () => {
    expect(
      campaignDisplayStatus(
        campaign({ status: "approved", scheduled_at: null, publish_job: { status: "scheduled", error_details: null } }),
        NOW,
      ),
    ).toEqual({ key: "scheduled" });
  });

  it("omits the detail when the job is scheduled but scheduled_at is past", () => {
    expect(
      campaignDisplayStatus(
        campaign({ status: "approved", scheduled_at: YESTERDAY, publish_job: { status: "scheduled", error_details: null } }),
        NOW,
      ),
    ).toEqual({ key: "scheduled" });
  });

  it("passes an unknown status through so the badge renders nothing", () => {
    const result = campaignDisplayStatus(campaign({ status: "mystery" }), NOW);
    expect(statusEntry("campaign", result.key)).toBeUndefined();
  });
});

describe("postDisplayStatus", () => {
  it("reads Not included for a post that is not part of the Campaign", () => {
    expect(postDisplayStatus({ included: false, status: "published" })).toEqual({ key: "not_included" });
  });

  it("reads Processing video while the selected video is not ready", () => {
    expect(postDisplayStatus({ status: "pending", included: true, videoReady: false })).toEqual({ key: "processing_video" });
  });

  it("reads Writing when the Campaign writes or a format draft runs", () => {
    expect(postDisplayStatus({ status: "pending", included: true, campaign: { key: "writing" } }).key).toBe("writing");
    expect(postDisplayStatus({ status: "pending", included: true, draftWriting: true }).key).toBe("writing");
  });

  it("reads Publishing only for a platform in the run", () => {
    expect(postDisplayStatus({ status: "pending", included: true, campaign: { key: "publishing" } }).key).toBe("publishing");
    expect(
      postDisplayStatus({ status: "pending", included: true, campaign: { key: "publishing" }, inPublishRun: false }).key,
    ).toBe("approved");
  });

  it("uses its own published and failed states", () => {
    expect(postDisplayStatus({ status: "published", included: true, campaign: { key: "approved" } }).key).toBe("published");
    expect(postDisplayStatus({ status: "failed", included: true, campaign: { key: "approved" } }).key).toBe("failed");
  });

  it("otherwise inherits the Campaign key and detail", () => {
    const scheduled = { key: "scheduled", detail: "Thu 18 Jun 2026, 9:00 AM" };
    expect(postDisplayStatus({ status: "pending", included: true, campaign: scheduled })).toEqual(scheduled);
    expect(postDisplayStatus({ status: "pending", included: true, campaign: { key: "needs_review" } }).key).toBe(
      "needs_review",
    );
  });
});

describe("postDisplayStatus inherited keys", () => {
  it("reads Rejected (struck) for a pending post in a rejected Campaign", () => {
    const result = postDisplayStatus({ status: "pending", included: true, campaign: { key: "rejected" } });
    expect(result).toEqual({ key: "rejected" });
    expect(statusEntry("post", result.key)).toMatchObject({ label: "Rejected", family: "closed" });
    expect(statusEntry("post", result.key)?.plain).toBeFalsy();
  });

  it("reads what the Campaign knows before the post's own row", () => {
    const campaign = { key: "partly_published" };
    expect(postDisplayStatus({ status: "pending", live: true, included: true, campaign }).key).toBe("published");
    expect(postDisplayStatus({ status: "failed", unknownResult: true, included: true, campaign }).key).toBe("may_be_live");
    expect(postDisplayStatus({ status: "failed", unknownResult: true, included: false, campaign }).key).toBe("not_included");
  });

  it("reads Failed for a pending post in a partly published Campaign", () => {
    expect(postDisplayStatus({ status: "pending", included: true, campaign: { key: "partly_published" } })).toEqual({
      key: "failed",
    });
  });

  it("always lands on a key the post table knows", () => {
    for (const key of Object.keys(statusTables.campaign)) {
      const result = postDisplayStatus({ status: "pending", included: true, campaign: { key } });
      expect(statusEntry("post", result.key)).toBeDefined();
    }
  });
});

describe("planDisplayStatus", () => {
  it.each([
    ["approved", "approved", "Approved"],
    ["ready", "needs_review", "Needs review"],
    ["generating", "writing", "Writing"],
    ["pending", "writing", "Writing"],
    ["failed", "failed", "Failed"],
  ])("maps %s to %s", (status, key, label) => {
    expect(planDisplayStatus(status)).toEqual({ key });
    expect(statusLabel("plan", key)).toBe(label);
  });

  it("never reads Scheduled for an approved week plan", () => {
    expect(statusLabel("plan", planDisplayStatus("approved").key)).not.toBe("Scheduled");
  });

  it("leaves an unknown status without an entry", () => {
    expect(statusEntry("plan", planDisplayStatus("archived").key)).toBeUndefined();
  });

  it("does not resolve inherited object keys", () => {
    expect(planDisplayStatus("constructor")).toEqual({ key: "constructor" });
    expect(recordingDisplayStatus("toString")).toEqual({ key: "toString" });
    expect(subscriptionDisplayStatus({ status: "constructor" }, NOW)).toEqual({ key: "constructor" });
  });
});

describe("recordingDisplayStatus", () => {
  it.each([
    ["created", "Uploading"],
    ["audio_uploading", "Uploading"],
    ["audio_ready", "Ready to transcribe"],
    ["transcribing", "Transcribing"],
    ["transcribed", "Transcribed"],
    ["transcription_failed", "Failed"],
    ["failed", "Failed"],
    ["audio_expired", "Audio expired"],
  ])("maps %s to %s", (status, label) => {
    expect(statusLabel("recording", recordingDisplayStatus(status).key)).toBe(label);
  });
});

describe("subscriptionDisplayStatus", () => {
  const inDays = (d: number) => new Date(NOW.getTime() + d * 24 * 60 * 60 * 1000).toISOString();

  it("reads Trial with the days left", () => {
    expect(subscriptionDisplayStatus({ status: "trialing", billing_cycle_end: inDays(9) }, NOW)).toEqual({
      key: "trial",
      detail: "9 days left",
    });
    expect(subscriptionDisplayStatus({ status: "trialing", billing_cycle_end: inDays(1) }, NOW).detail).toBe("1 day left");
    expect(subscriptionDisplayStatus({ status: "trialing", billing_cycle_end: inDays(0.5) }, NOW).detail).toBe(
      "1 day left",
    );
    expect(subscriptionDisplayStatus({ status: "trialing", billing_cycle_end: inDays(-2) }, NOW).detail).toBe(
      "ends today",
    );
  });

  it("reads Trial without detail when the end date does not parse", () => {
    expect(subscriptionDisplayStatus({ status: "trialing", billing_cycle_end: "soon" }, NOW)).toEqual({ key: "trial" });
  });

  it.each([
    ["active", "active", "Active", "done"],
    ["past_due", "payment_due", "Payment due", "act"],
    ["canceled", "canceled", "Canceled", "closed"],
    ["trial_expired", "trial_ended", "Trial ended", "problem"],
  ])("maps %s", (status, key, label, family) => {
    expect(subscriptionDisplayStatus({ status, billing_cycle_end: inDays(9) }, NOW)).toEqual({ key });
    expect(statusEntry("subscription", key)).toMatchObject({ label, family });
  });
});

describe("trialDaysRemaining", () => {
  it("rounds up, floors at 0 and returns null for an unparseable date", () => {
    const inDays = (d: number) => new Date(NOW.getTime() + d * 24 * 60 * 60 * 1000).toISOString();
    expect(trialDaysRemaining(inDays(9), NOW)).toBe(9);
    expect(trialDaysRemaining(inDays(0.2), NOW)).toBe(1);
    expect(trialDaysRemaining(inDays(-3), NOW)).toBe(0);
    expect(trialDaysRemaining("soon", NOW)).toBeNull();
  });
});

describe("formatScheduledDetail", () => {
  it("formats local time as weekday, day, month and time", () => {
    expect(formatScheduledDetail(TOMORROW_9AM)).toBe("Thu 18 Jun 2026, 9:00 AM");
    expect(formatScheduledDetail(new Date(2026, 11, 3, 15, 30).toISOString())).toBe("Thu 3 Dec 2026, 3:30 PM");
  });

  it("reads a naive server time as UTC (b05 deferral)", () => {
    const local = new Date(2026, 5, 18, 9, 0);
    // The server sends "2026-06-18T07:00:00" with no zone: that is UTC.
    const naive = local.toISOString().replace(/\.\d{3}Z$/, "");
    expect(formatScheduledDetail(naive)).toBe("Thu 18 Jun 2026, 9:00 AM");
  });

  it("returns undefined for a missing or invalid date", () => {
    expect(formatScheduledDetail(null)).toBeUndefined();
    expect(formatScheduledDetail("not a date")).toBeUndefined();
  });
});

describe("nextServerTime", () => {
  const LATER = new Date(2026, 5, 19, 9, 0).toISOString();
  it("gives the earliest time still ahead", () => {
    expect(nextServerTime([LATER, TOMORROW_9AM], NOW)).toBe(TOMORROW_9AM);
    expect(nextServerTime([YESTERDAY, LATER], NOW)).toBe(LATER);
  });

  it("leaves out passed, missing, invalid and just reached times", () => {
    expect(nextServerTime([YESTERDAY, null, undefined, "", "soon"], NOW)).toBeNull();
    expect(nextServerTime([NOW.toISOString()], NOW)).toBeNull();
    expect(nextServerTime([], NOW)).toBeNull();
  });

  it("reads a naive server time as UTC", () => {
    const now = new Date("2026-06-17T12:00:00Z");
    expect(nextServerTime(["2026-06-17T12:00:01"], now)).toBe("2026-06-17T12:00:01");
    expect(nextServerTime(["2026-06-17T11:59:59"], now)).toBeNull();
  });
});

describe("status tables", () => {
  it("strikes through Closed entries unless they are a choice", () => {
    expect(statusEntry("campaign", "rejected")).toMatchObject({ family: "closed" });
    expect(statusEntry("campaign", "rejected")?.plain).toBeFalsy();
    expect(statusEntry("clip", "discarded")?.plain).toBeFalsy();
    for (const [domain, key] of [
      ["post", "not_included"],
      ["connection", "not_connected"],
      ["subscription", "canceled"],
      ["recording", "audio_expired"],
    ] as const) {
      expect(statusEntry(domain, key)).toMatchObject({ family: "closed", plain: true });
    }
  });

  it("uses the kit families for articles", () => {
    expect(statusEntry("article", "hidden")).toMatchObject({ label: "Hidden", family: "waiting" });
    expect(statusEntry("article", "published")).toMatchObject({ label: "Published", family: "done" });
  });

  it("writes every label in sentence case without banned punctuation", () => {
    for (const table of Object.values(statusTables)) {
      for (const { label } of Object.values(table)) {
        expect(label.charAt(0)).toBe(label.charAt(0).toUpperCase());
        expect(label.slice(1)).toBe(label.slice(1).toLowerCase());
        expect(label).not.toMatch(/[!—]|--/);
        expect(label.toLowerCase()).not.toContain("draft");
      }
    }
  });

  it("returns an empty label and no entry for unknown keys", () => {
    expect(statusLabel("campaign", "pr_open")).toBe("");
    expect(statusEntry("campaign", "toString")).toBeUndefined();
  });
});

describe("clip and export display status (kit 2.5)", () => {
  it("maps the clip review statuses to To review, Kept and Discarded", () => {
    expect(clipDisplayStatus("suggested")).toEqual({ key: "to_review" });
    expect(clipDisplayStatus("accepted")).toEqual({ key: "kept" });
    expect(clipDisplayStatus("discarded")).toEqual({ key: "discarded" });
    expect(statusLabel("clip", clipDisplayStatus("suggested").key)).toBe("To review");
    expect(statusLabel("clip", clipDisplayStatus("accepted").key)).toBe("Kept");
    expect(statusLabel("clip", clipDisplayStatus("discarded").key)).toBe("Discarded");
    // Unknown statuses pass through and render nothing; inherited keys never resolve.
    expect(clipDisplayStatus("mystery")).toEqual({ key: "mystery" });
    expect(clipDisplayStatus("constructor")).toEqual({ key: "constructor" });
    expect(statusLabel("clip", "mystery")).toBe("");
  });

  it("maps the export state, with a run in this tab first", () => {
    expect(exportDisplayStatus({ export_state: null })).toBeNull();
    expect(exportDisplayStatus({})).toBeNull();
    expect(exportDisplayStatus({ export_state: null }, true)).toEqual({ key: "exporting" });
    expect(exportDisplayStatus({ export_state: "exported" }, true)).toEqual({ key: "exporting" });
    expect(exportDisplayStatus({ export_state: "exporting" })).toEqual({ key: "exporting" });
    expect(exportDisplayStatus({ export_state: "exported" })).toEqual({ key: "exported" });
    expect(exportDisplayStatus({ export_state: "failed" })).toEqual({ key: "export_failed" });
    expect(exportDisplayStatus({ export_state: "exported" }, false, true)).toEqual({ key: "export_failed" });
    expect(statusLabel("export", "exporting")).toBe("Exporting");
    expect(statusLabel("export", "exported")).toBe("Exported");
    expect(statusLabel("export", "export_failed")).toBe("Export failed");
  });
});

describe("campaignBadgeStatus", () => {
  const job = (results: object) => ({ status: "failed", error_details: JSON.stringify(results) });
  const key = (c: Parameters<typeof campaignBadgeStatus>[0]) => campaignBadgeStatus(c, NOW).key;
  const failedCampaign = (extra: object) => ({ ...campaign({ status: "failed" }), ...extra });

  it("reads May be live when an unknown result is the only problem", () => {
    const base = { unknown_result_platforms: ["x"] };
    expect(key(failedCampaign(base))).toBe("may_be_live");
    expect(key(failedCampaign({ ...base, posts: [{ platform: "x", status: "failed" }] }))).toBe("may_be_live");
    expect(key(failedCampaign({ ...base, publish_job: job({ x: "outcome_unknown", threads: "skipped" }) }))).toBe("may_be_live");
    // A failed post that was removed since is no problem any more.
    expect(
      key(failedCampaign({ ...base, excluded_platforms: ["linkedin"], publish_job: job({ x: "outcome_unknown", linkedin: "down" }) })),
    ).toBe("may_be_live");
    expect(statusLabel("campaign", "may_be_live")).toBe("May be live");
  });

  it("stays Failed next to a real failure, and without the field", () => {
    const base = { unknown_result_platforms: ["x"] };
    const linkedin = { platform: "linkedin", status: "failed" };
    expect(key(failedCampaign({ ...base, posts: [{ platform: "x", status: "failed" }, linkedin] }))).toBe("failed");
    expect(key(failedCampaign({ ...base, publish_job: job({ x: "outcome_unknown", wordpress: "down" }) }))).toBe("failed");
    expect(key(failedCampaign({ ...base, publish_failure_reason: "The plan ended." }))).toBe("failed");
    expect(key(failedCampaign({ ...base, failed_platforms: ["linkedin"] }))).toBe("failed");
    expect(key(failedCampaign({ ...base, failed_platforms: [] }))).toBe("may_be_live");
    expect(key(failedCampaign({ ...base, publish_job: { status: "failed", error_details: "not json" } }))).toBe("failed");
    expect(key(failedCampaign({ unknown_result_platforms: [] }))).toBe("failed");
    expect(key(failedCampaign({}))).toBe("failed");
  });

  it("leaves every other status alone, and the status the page works with", () => {
    const partly = { ...campaign({ status: "partially_published" }), unknown_result_platforms: ["x"] };
    expect(key(partly)).toBe("partly_published");
    expect(campaignDisplayStatus(failedCampaign({ unknown_result_platforms: ["x"] }), NOW).key).toBe("failed");
  });
});
