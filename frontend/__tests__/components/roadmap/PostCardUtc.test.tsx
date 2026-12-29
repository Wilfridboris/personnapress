// A zone where UTC and local parsing land on different days near midnight.
process.env.TZ = "America/New_York";

import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, within, waitFor, act } from "@testing-library/react";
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
import { roadmapsApi } from "@/lib/api";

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

  it("shows a removed post as Not included with a named Restore", () => {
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
    expect(screen.getByText("Not included")).toBeInTheDocument();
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
    const platform = screen.getByText("Instagram, Post");
    expect(platform.className).not.toContain("truncate");
    expect(platform.parentElement?.className).toContain("whitespace-nowrap");
    expect(screen.getByText("Contrarian take").className).toContain("whitespace-nowrap");
    expect(screen.getByText("Not included")).toBeInTheDocument();
  });
});

describe("PostCard format, badge and video (s40)", () => {
  function post(extra: Record<string, unknown> = {}): RoadmapCampaignSummary {
    return {
      ...campaign(),
      platform_hint: "linkedin",
      linkedin_post: "Hello",
      x_post: null,
      status: "pending_approval",
      ...extra,
    } as RoadmapCampaignSummary;
  }

  function renderCard(c: RoadmapCampaignSummary) {
    return render(<PostCard campaign={c} scheduledFor={null} onEdit={vi.fn()} onUpdate={vi.fn()} />);
  }

  it("names the format: a feed post reads Post", () => {
    renderCard(post());
    expect(screen.getByText("LinkedIn, Post")).toBeInTheDocument();
  });

  it("reads LinkedIn, Video and Instagram, Reel", () => {
    const { unmount } = renderCard(post({ platform: "linkedin", post_format: "video" }));
    expect(screen.getByText("LinkedIn, Video")).toBeInTheDocument();
    unmount();
    renderCard(post({ platform_hint: "instagram", instagram_caption: "Hi", platform: "instagram", post_format: "reel" }));
    expect(screen.getByText("Instagram, Reel")).toBeInTheDocument();
  });

  it("keeps the blog header without a format", () => {
    renderCard(post({ platform_hint: "blog_full", blog_title: "An article", platform: "blog" }));
    expect(screen.getByText("Blog")).toBeInTheDocument();
    expect(screen.queryByText(/Blog, /)).not.toBeInTheDocument();
  });

  it("uses the kit StatusBadge with the Campaign mapping, in sentence case", () => {
    const { unmount } = renderCard(post());
    expect(screen.getByText("Needs review")).toBeInTheDocument();
    unmount();
    const published = renderCard(post({ status: "published" }));
    expect(screen.getByText("Published")).toBeInTheDocument();
    expect(screen.queryByText("PUBLISHED")).not.toBeInTheDocument();
    published.unmount();
    renderCard(post({ status: "failed" }));
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });

  it("drops the uppercase label styling", () => {
    renderCard(post({ angle: "contrarian" }));
    const row = screen.getByTestId("post-card-labels");
    expect(row.innerHTML).not.toContain("uppercase");
  });

  it("shows the image through MediaThumb with its alt", () => {
    renderCard(post({ image_url: "https://img/a.png", image_alt: "A chart" }));
    const img = screen.getByRole("img", { name: "A chart" });
    expect(img.closest("[data-media-thumb]")).toHaveAttribute("data-media-thumb", "ready");
    expect(screen.getByRole("button", { name: "Replace the image of the LinkedIn post" })).toBeInTheDocument();
  });

  it("shows the video of a Video post with its state and no image controls", () => {
    renderCard(
      post({
        platform: "linkedin",
        post_format: "video",
        image_url: "https://img/a.png",
        video: { id: "v1", url: "https://v/1.mp4", status: "pending", duration_seconds: 24 },
        fit: null,
      }),
    );
    const thumb = screen.getByRole("img", { name: "Video for this LinkedIn post" });
    expect(thumb.closest("[data-media-thumb]")).toHaveAttribute("data-media-thumb", "processing");
    expect(screen.queryByRole("button", { name: /Replace the image/ })).not.toBeInTheDocument();
    expect(screen.getByText("Processing video")).toBeInTheDocument();
    const line = screen.getByTestId("post-card-not-ready");
    expect(line).toHaveTextContent("Not ready: the video is still processing.");
    expect(line).toHaveAttribute("data-kind", "processing");
    expect(line.querySelector(".animate-spin, [class*='animate-spin']")).not.toBeNull();
  });

  it("says a Reel without a video is not ready", () => {
    renderCard(post({ platform_hint: "instagram", instagram_caption: "Hi", platform: "instagram", post_format: "reel", video: null }));
    expect(screen.getByTestId("post-card-not-ready")).toHaveTextContent("Not ready: choose a video for this Reel.");
    // The image cue is for a Post only.
    expect(screen.queryByText("Needs an image to publish")).not.toBeInTheDocument();
  });

  it("gives the backend reason for an unfit video", () => {
    renderCard(
      post({
        platform_hint: "instagram",
        instagram_caption: "Hi",
        platform: "instagram",
        post_format: "reel",
        video: { id: "v1", url: "https://v/1.mp4", status: "ready", duration_seconds: 10 },
        fit: { fits: false, messages: ["Reels need a vertical video (9:16)."], blocker: null },
      }),
    );
    expect(screen.getByTestId("post-card-not-ready")).toHaveTextContent(
      "Not ready: Reels need a vertical video (9:16).",
    );
  });

  it("asks for another video when the video is neither pending nor ready, without a spinner", () => {
    renderCard(
      post({
        platform_hint: "instagram",
        instagram_caption: "Hi",
        platform: "instagram",
        post_format: "reel",
        video: { id: "v1", url: "https://v/1.mp4", status: "failed", duration_seconds: null },
        fit: null,
      }),
    );
    const line = screen.getByTestId("post-card-not-ready");
    expect(line).toHaveTextContent("Not ready: choose another video for this Reel.");
    expect(line).toHaveAttribute("data-kind", "dead");
    expect(line.querySelector("[class*='animate-spin']")).toBeNull();
    // Not "Processing video": the video is not being checked.
    expect(screen.queryByText("Processing video")).not.toBeInTheDocument();
  });

  it("uses the video's stored alt text when it has one", () => {
    renderCard(
      post({
        platform: "linkedin",
        post_format: "video",
        video: { id: "v1", url: "https://v/1.mp4", status: "ready", duration_seconds: 5, alt: "Our team at work" },
        fit: { fits: true, messages: [], blocker: null },
      }),
    );
    expect(screen.getByRole("img", { name: "Our team at work" })).toBeInTheDocument();
  });

  it("shows Scheduled for an approved post with a future time, Approved without one", () => {
    const { unmount } = render(
      <PostCard
        campaign={post({ status: "approved", scheduled_for: "2099-01-05T09:00:00" })}
        scheduledFor="2099-01-05T09:00:00"
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />,
    );
    expect(screen.getByText("Scheduled")).toBeInTheDocument();
    unmount();
    renderCard(post({ status: "approved", scheduled_for: null }));
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();
  });

  it("shows the picked file while the image uploads, then revokes it", async () => {
    let finish: (v: { image_url: string }) => void = () => undefined;
    vi.mocked(roadmapsApi.uploadCampaignImage).mockImplementation(
      () => new Promise((resolve) => { finish = resolve; }),
    );
    const createObjectURL = vi.fn(() => "blob:picked");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const onUpdate = vi.fn();
    render(
      <PostCard
        campaign={post({ image_url: "https://img/a.png", image_alt: "Old" })}
        scheduledFor={null}
        onEdit={vi.fn()}
        onUpdate={onUpdate}
      />,
    );
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "b.png", { type: "image/png" })] } });
    await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "blob:picked"));
    await act(async () => finish({ image_url: "https://img/b.png" }));
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:picked");
    expect(onUpdate).toHaveBeenCalledWith({ image_url: "https://img/b.png", image_alt: null });
  });

  it("has no reason line for a fitting video or a published post", () => {
    const fitting = {
      platform: "linkedin",
      post_format: "video",
      video: { id: "v1", url: "https://v/1.mp4", status: "ready", duration_seconds: 10 },
      fit: { fits: true, messages: [], blocker: null },
    };
    const { unmount } = renderCard(post(fitting));
    expect(screen.queryByTestId("post-card-not-ready")).not.toBeInTheDocument();
    unmount();
    renderCard(post({ ...fitting, video: null, status: "published" }));
    expect(screen.queryByTestId("post-card-not-ready")).not.toBeInTheDocument();
  });
});

describe("PostCard with an unknown result", () => {
  const card = (extra: Partial<RoadmapCampaignSummary>) =>
    render(
      <PostCard
        campaign={{ ...campaign(), platform_hint: "linkedin", linkedin_post: "Hello", x_post: null, ...extra }}
        scheduledFor={null}
        onEdit={vi.fn()}
        onUpdate={vi.fn()}
      />,
    );

  it("reads May be live and leads to the post's question", () => {
    card({ status: "failed", unknown_result_platforms: ["linkedin"], post_format: "video", video: null });
    expect(screen.getByText("May be live")).toBeInTheDocument();
    expect(screen.queryByText("Failed")).toBeNull();
    expect(screen.queryByTestId("post-card-not-ready")).toBeNull();
    expect(screen.getByRole("link", { name: /^Go to LinkedIn post/ })).toHaveAttribute(
      "href",
      `/campaigns/${campaign().id}#post-linkedin`,
    );
  });

  it("does so for a blog, whichever it went to", () => {
    card({ platform_hint: "blog_full", platform: "blog", status: "partially_published", unknown_result_platforms: ["wordpress"] });
    expect(screen.getByText("May be live")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Go to WordPress post/ })).toHaveAttribute("href", `/campaigns/${campaign().id}`);
  });

  it("reads Failed without the field, and Partly published where that is what happened", () => {
    const { unmount } = card({ status: "failed" });
    expect(screen.getByText("Failed")).toBeInTheDocument();
    unmount();
    card({ status: "partially_published", unknown_result_platforms: ["threads"] });
    expect(screen.getByText("Partly published")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open full campaign page/ })).toBeInTheDocument();
  });
});
