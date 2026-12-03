// A zone where UTC and local parsing land on different days near midnight.
process.env.TZ = "America/New_York";

import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import type { RoadmapCampaignSummary } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn() },
  APIError: class APIError extends Error {},
}));

import { PostCard } from "@/components/roadmap/PostCard";

function campaign(): RoadmapCampaignSummary {
  return {
    id: "c1",
    campaign_type: "x",
    platform_hint: "x",
    x_post: "Late post",
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "approved",
    // Wednesday 02:30 UTC is Tuesday 22:30 in New York.
    scheduled_for: "2026-07-08T02:30:00",
  };
}

describe("PostCard time near midnight", () => {
  it("runs under a zone where local and UTC parsing differ", () => {
    expect(new Date("2026-07-08T02:30:00").getTime()).not.toBe(Date.UTC(2026, 6, 8, 2, 30));
  });

  it("shows the server time, parsed as UTC, in local time", () => {
    render(
      <PostCard
        campaign={campaign()}
        scheduledFor={campaign().scheduled_for}
        isRemoved={false}
        onRemove={vi.fn()}
        onUndo={vi.fn()}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.getByText(/Tue\s+10:30\s*PM/)).toBeInTheDocument();
    expect(screen.queryByText(/Wed/)).not.toBeInTheDocument();
  });

  it("hides Remove when the post can no longer be removed", () => {
    render(
      <PostCard
        campaign={campaign()}
        scheduledFor={campaign().scheduled_for}
        isRemoved={false}
        onUndo={vi.fn()}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Edit X post/ })).toBeInTheDocument();
  });
});
