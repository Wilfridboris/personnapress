// Fixed zone so the local day of each post is known.
process.env.TZ = "UTC";

import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import type { RoadmapCampaignSummary } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-abc" }),
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn() },
  APIError: class APIError extends Error {},
}));

// The real PostCard and MediaThumb: nothing inside a card may outgrow its column.
import { WeekGrid } from "@/components/roadmap/WeekGrid";

// A fixed pixel or rem width (w-[208px], min-w-[30rem]) can outgrow the column.
const FIXED_WIDTH = /(^|\s|:)(min-)?w-\[\d+(\.\d+)?(px|rem)\]/;
// Tailwind width scale steps wider than the narrowest column (about 180px).
const WIDE_SCALE = /(^|\s)(min-)?w-(4[8-9]|[5-9]\d|\d{3,})(\s|$)/;

function post(overrides: Partial<RoadmapCampaignSummary>): RoadmapCampaignSummary {
  return {
    id: "c1",
    campaign_type: "social",
    platform_hint: "linkedin",
    x_post: null,
    linkedin_post: "A LinkedIn post with enough words to wrap across the card more than once.",
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "pending_approval",
    schedulable: true,
    scheduled_for: "2026-07-08T10:00:00",
    ...overrides,
  };
}

describe("WeekGrid widths with real cards", () => {
  it("renders image, video and text cards with no fixed width wider than their column", () => {
    const { container } = render(
      <WeekGrid
        campaigns={[
          post({ id: "img", image_url: "https://img.example/a.png", image_alt: "A desk" }),
          post({
            id: "vid",
            platform_hint: "instagram",
            linkedin_post: null,
            instagram_caption: "Reel text",
            post_format: "reel",
            video: { id: "v1", url: "https://v.example/a.mp4", status: "ready", width: 1080, height: 1920 },
            fit: { fits: false, messages: ["Reels need a vertical video (9:16)."], blocker: null },
          }),
          post({ id: "txt", platform_hint: "x", linkedin_post: null, x_post: "Short" }),
          post({ id: "pub", status: "published", scheduled_for: "2026-07-09T10:00:00" }),
        ]}
        weekStartDate="2026-07-06"
        onRemove={vi.fn()}
        onRestore={vi.fn()}
        onUpdateCampaign={vi.fn()}
      />
    );
    const grid = within(screen.getByRole("region", { name: "Wed 8 Jul" })).getByTestId("day-grid");
    expect(grid.querySelectorAll(":scope > li")).toHaveLength(3);
    // The cards and their media really rendered.
    expect(container.querySelector("img")).not.toBeNull();

    expect(container.querySelector(".overflow-x-auto")).toBeNull();
    for (const el of container.querySelectorAll<HTMLElement>("*")) {
      const cls = typeof el.className === "string" ? el.className : (el.getAttribute("class") ?? "");
      expect(cls, cls).not.toMatch(FIXED_WIDTH);
      expect(cls, cls).not.toMatch(WIDE_SCALE);
      const width = el.style.width || el.style.minWidth;
      if (width) expect(width, width).not.toMatch(/^\d+(\.\d+)?(px|rem)$/);
    }
  });
});
