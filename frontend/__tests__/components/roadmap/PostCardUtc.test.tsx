// A zone where UTC and local parsing land on different days near midnight.
process.env.TZ = "America/New_York";

import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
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
        onRemove={vi.fn()}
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
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Edit X post/ })).toBeInTheDocument();
  });

  it("shows a removed post with the Removed badge and a named Restore", () => {
    const onRestore = vi.fn();
    render(
      <PostCard
        campaign={{ ...campaign(), status: "rejected", scheduled_for: null }}
        scheduledFor={null}
        onRestore={onRestore}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.getByText("Removed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit/ })).not.toBeInTheDocument();
    // No time: the name carries an excerpt of the text.
    screen.getByRole("button", { name: "Restore X post: Late post" }).click();
    expect(onRestore).toHaveBeenCalled();
  });

  it("uses the stored alt text, or names the platform", () => {
    const { unmount } = render(
      <PostCard
        campaign={{ ...campaign(), status: "published", image_url: "https://img/a.png", image_alt: "A chart of sales" }}
        scheduledFor={null}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.getByRole("img")).toHaveAttribute("alt", "A chart of sales");
    unmount();
    render(
      <PostCard
        campaign={{ ...campaign(), status: "published", image_url: "https://img/a.png", image_alt: null }}
        scheduledFor={null}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.getByRole("img")).toHaveAttribute("alt", "Image for the X post");
  });

  it("is a focusable card named with its day and time", () => {
    render(
      <PostCard campaign={campaign()} scheduledFor={campaign().scheduled_for} onEdit={vi.fn()} onUpdate={vi.fn()} />
    );
    const card = screen.getByRole("group", { name: "X post, Tue 7 Jul 10:30 PM" });
    expect(card).toHaveAttribute("data-card-id", "c1");
    expect(card).toHaveAttribute("tabindex", "-1");
    card.focus();
    expect(card).toHaveFocus();
  });

  it("names a post with no time by an excerpt of up to 40 characters", () => {
    const long = "Three lessons from shipping every week for a year";
    render(
      <PostCard
        campaign={{ ...campaign(), x_post: long, scheduled_for: null, status: "rejected" }}
        scheduledFor={null}
        onRestore={vi.fn()}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    expect(
      screen.getByRole("button", { name: "Restore X post: Three lessons from shipping every week f…" })
    ).toBeInTheDocument();
  });

  it("shows Removing and disables Remove while the remove is in flight", () => {
    render(
      <PostCard
        campaign={{ ...campaign(), status: "pending_approval" }}
        scheduledFor={campaign().scheduled_for}
        onRemove={vi.fn()}
        pending="removing"
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    const remove = screen.getByRole("button", { name: /^Remove X post/ });
    expect(remove).toHaveAttribute("aria-disabled", "true");
    expect(remove).toHaveAttribute("aria-busy", "true");
    // Both labels stay in the DOM (one grid cell keeps the width), so check which is shown.
    const shown = within(remove).getByText("Removing");
    expect(shown).not.toHaveAttribute("aria-hidden");
    expect(shown).not.toHaveClass("invisible");
    const idle = within(remove).getByText("Remove");
    expect(idle).toHaveAttribute("aria-hidden", "true");
    expect(idle).toHaveClass("invisible");
  });

  it("shows Restoring and ignores clicks while the restore is in flight", () => {
    const onRestore = vi.fn();
    render(
      <PostCard
        campaign={{ ...campaign(), status: "rejected" }}
        scheduledFor={campaign().scheduled_for}
        onRestore={onRestore}
        pending="restoring"
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    const restore = screen.getByRole("button", { name: /^Restore X post/ });
    expect(restore).toHaveAttribute("aria-busy", "true");
    expect(restore).toHaveAttribute("aria-disabled", "true");
    const shown = within(restore).getByText("Restoring");
    expect(shown).not.toHaveAttribute("aria-hidden");
    expect(shown).not.toHaveClass("invisible");
    const idle = within(restore).getByText("Restore");
    expect(idle).toHaveAttribute("aria-hidden", "true");
    fireEvent.click(restore);
    expect(onRestore).not.toHaveBeenCalled();
  });

  it("reports a keyboard Remove apart from a click", () => {
    const onRemove = vi.fn();
    render(
      <PostCard
        campaign={{ ...campaign(), status: "pending_approval" }}
        scheduledFor={campaign().scheduled_for}
        onRemove={onRemove}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    const remove = screen.getByRole("button", { name: /^Remove X post/ });
    fireEvent.click(remove, { detail: 0 });
    fireEvent.click(remove, { detail: 1 });
    expect(onRemove.mock.calls).toEqual([[true], [false]]);
  });
});

describe("PostCard label row", () => {
  it("keeps the platform name whole and lets the row wrap beside a long angle and a badge", () => {
    render(
      <PostCard
        campaign={{
          ...campaign(),
          platform_hint: "instagram",
          instagram_caption: "Caption",
          angle: "contrarian",
          status: "rejected",
        }}
        scheduledFor={null}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />
    );
    const row = screen.getByTestId("post-card-labels");
    expect(row.className).toContain("flex-wrap");
    const platform = screen.getByText("Instagram");
    expect(platform.className).not.toContain("truncate");
    expect(platform.parentElement?.className).toContain("whitespace-nowrap");
    expect(screen.getByText("Contrarian take").className).toContain("whitespace-nowrap");
    expect(screen.getByText("Removed")).toBeInTheDocument();
  });
});
