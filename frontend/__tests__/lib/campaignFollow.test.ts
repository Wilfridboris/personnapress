import { describe, expect, it } from "vitest";
import { campaignPollDelay, campaignState, tooLateText } from "@/lib/campaignFollow";
import type { Campaign } from "@/lib/types";

const NOW = Date.UTC(2026, 11, 29, 12, 0, 0);
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString().replace("Z", "");
const campaign = (overrides: Partial<Campaign> = {}) => ({ id: "c", status: "approved", scheduled_at: null, ...overrides }) as Campaign;
const delay = (overrides: Partial<Campaign>) => campaignPollDelay(campaign(overrides), NOW);
const job = (status: string, error_details: string | null = null) => ({ id: "j", attempt_count: 1, status, error_details });

describe("campaignPollDelay", () => {
  it("asks soon after the next time, of the posts or the Blog", () => {
    expect(delay({ scheduled_at: at(2) })).toBe(125_000);
    expect(delay({ scheduled_at: at(2), article_scheduled_at: at(1) })).toBe(65_000);
    expect(delay({ status: "published", scheduled_at: at(-60), article_scheduled_at: at(1) })).toBe(65_000);
    // Never one long wait: the clock of the computer can sleep.
    expect(delay({ scheduled_at: at(600) })).toBe(300_000);
  });

  it("asks often once it is due and while it is publishing, and less often when it is late", () => {
    expect(delay({ scheduled_at: at(-1) })).toBe(15_000);
    expect(delay({ scheduled_at: at(-30) })).toBe(60_000);
    expect(delay({ publish_job: job("in_progress") })).toBe(5_000);
  });

  it("stops when nothing waits", () => {
    expect(delay({})).toBe(false);
    expect(delay({ publish_job: job("complete") })).toBe(false);
    expect(delay({ status: "published", scheduled_at: at(-30) })).toBe(false);
    expect(delay({ status: "failed" })).toBe(false);
    // Held for review: its time does nothing.
    expect(delay({ status: "pending_approval", scheduled_at: at(1) })).toBe(false);
    expect(delay({ status: "rejected", article_scheduled_at: at(1) })).toBe(false);
  });
});

describe("campaignState", () => {
  it("changes with where the Campaign stands, not with its text or missing fields", () => {
    const base = campaign({ x_post: "One" });
    expect(campaignState(campaign({ x_post: "Two", published_platforms: [] }))).toBe(campaignState(base));
    expect(campaignState(campaign({ status: "published" }))).not.toBe(campaignState(base));
    expect(campaignState(campaign({ article_status: "published" }))).not.toBe(campaignState(base));
    expect(campaignState(campaign({ unknown_result_platforms: ["x"] }))).not.toBe(campaignState(base));
    // One of several times went out, or a post failed while the others wait.
    expect(campaignState(campaign({ failed_platforms: ["x"] }))).not.toBe(campaignState(base));
    const runs = [
      { scheduled_at: at(1), platforms: ["x"] },
      { scheduled_at: at(9), platforms: ["linkedin"] },
    ];
    expect(campaignState(campaign({ schedule_runs: runs }))).not.toBe(campaignState(campaign({ schedule_runs: runs.slice(1) })));
  });
});

describe("tooLateText", () => {
  it("says what became of the schedule", () => {
    expect(tooLateText(campaign({ status: "published" }), false)).toBe("This Campaign is already published.");
    expect(tooLateText(campaign({ status: "partially_published" }), false)).toMatch(/^Part of this Campaign is already/);
    expect(tooLateText(campaign({ publish_job: job("in_progress") }), false)).toBe("This Campaign is being published now.");
    expect(tooLateText(campaign({ status: "failed" }), false)).toMatch(/failed/);
    expect(
      tooLateText(
        campaign({ status: "failed", unknown_result_platforms: ["x"], publish_job: job("failed", '{"x":"outcome_unknown"}') }),
        false,
      ),
    ).toMatch(/may be live/);
    expect(tooLateText(campaign({ status: "published", article_status: "published" }), true)).toBe("The Blog is already published.");
  });

  it("leaves the server's reason when nothing went out", () => {
    expect(tooLateText(campaign(), false)).toBeNull();
    expect(tooLateText(campaign({ status: "published", article_status: "hidden" }), true)).toBeNull();
  });
});
