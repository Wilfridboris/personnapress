// A zone where UTC and local parsing land on different days near midnight.
process.env.TZ = "America/New_York";

import { describe, it, expect, vi } from "vitest";
import type { RoadmapCampaignSummary } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn(), approve: vi.fn() },
  APIError: class APIError extends Error {},
}));

import { groupPostsByDay } from "@/components/roadmap/WeekGrid";
import { scheduleSummary } from "@/components/roadmap/StickyApproveFooter";

function post(): RoadmapCampaignSummary {
  return {
    id: "late",
    campaign_type: "x",
    platform_hint: "x",
    x_post: "Late post",
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "pending_approval",
    // Wednesday 02:30 UTC is Tuesday 22:30 in New York.
    scheduled_for: "2026-07-08T02:30:00",
    schedulable: true,
  };
}

describe("plan days in New York", () => {
  it("runs under a zone where local and UTC parsing differ", () => {
    expect(new Date("2026-07-08T02:30:00").getTime()).not.toBe(Date.UTC(2026, 6, 8, 2, 30));
  });

  it("puts a 02:30 UTC post on the local Tuesday row", () => {
    const { rows } = groupPostsByDay([post()], "2026-07-06");
    const tue = rows.find((r) => r.label === "Tue 7 Jul")!;
    const wed = rows.find((r) => r.label === "Wed 8 Jul")!;
    expect(tue.posts.map((p) => p.id)).toEqual(["late"]);
    expect(wed.posts).toHaveLength(0);
  });

  it("summarises it on Tue 7 Jul at 10:30 PM", () => {
    expect(scheduleSummary([post()]).text).toBe("1 post: 1 X. Tue 7 Jul at 10:30 PM.");
  });
});
