import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, act, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalGateClient } from "@/app/(app)/campaigns/[id]/ApprovalGateClient";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { ApprovalPanel } from "@/app/(app)/campaigns/[id]/approval-panel";
import { campaignsApi } from "@/lib/api";
import type { Campaign } from "@/lib/types";

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

const mockAddToast = vi.fn();

vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) =>
    selector({ addToast: mockAddToast }),
}));

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => undefined,
}));

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    regenerateImage: vi.fn(),
    patchImage: vi.fn(),
    getPostFormats: vi.fn().mockResolvedValue({ posts: [] }),
  },
  imagesApi: { upload: vi.fn() },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  APIError: class APIError extends Error {},
}));

vi.mock("next/image", () => ({
  default: ({ src, alt }: { src: string; alt: string }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={src} alt={alt} />
  ),
}));

vi.mock("@/components/campaigns/BlogEditor", () => ({
  BlogEditor: vi.fn(() => null),
}));

vi.mock("@/components/campaigns/SocialPostEditors", () => ({
  SocialPostEditors: vi.fn(() => null),
}));

vi.mock("@/app/(app)/campaigns/[id]/approval-panel", () => ({
  ApprovalPanel: vi.fn(() => null),
}));

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "campaign-123",
    client_id: "client-456",
    brain_dump: "test brain dump",
    blog_html: null,
    x_post: "x post content",
    linkedin_post: null,
    image_url: null,
    image_alt: null,
    status: "pending_approval",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
    generation_job_status: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    ...overrides,
  };
}

describe("Campaign page H1 (lib/campaignTitle.ts)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function h1For(overrides: Partial<Campaign>) {
    render(<ApprovalGateClient campaign={makeCampaign(overrides)} />, { wrapper });
    return screen.getByRole("heading", { level: 1 });
  }

  it("uses the article H1, decoding entities", () => {
    h1For({ blog_html: "<h1>Tom &amp; Jerry&#39;s &quot;plan&quot; &#x2F; &#8217;26</h1><p>Body</p>" });
    expect(
      screen.getByRole("heading", { level: 1, name: "Tom & Jerry's \"plan\" / ’26" }),
    ).toBeInTheDocument();
  });

  it("finds an article H1 after a long preamble", () => {
    const preamble = `<p>${"a".repeat(5000)}</p>`;
    h1For({ blog_html: `${preamble}<h1>Late title</h1>` });
    expect(screen.getByRole("heading", { level: 1, name: "Late title" })).toBeInTheDocument();
  });

  it("uses the clip title when there is no article", () => {
    h1For({ origin: { type: "clip", clip_id: "c", recording_id: "r", title: "Keynote opener", copy_job_id: null } });
    expect(screen.getByRole("heading", { level: 1, name: "Keynote opener" })).toBeInTheDocument();
  });

  it("uses the first post text for a Threads-only Campaign", () => {
    h1For({ campaign_type: "social_only", x_post: null, threads_post: "Threads only words" });
    expect(screen.getByRole("heading", { level: 1, name: "Threads only words" })).toBeInTheDocument();
  });

  it("says Writing while the text is being written", () => {
    h1For({ x_post: null, generation_job_status: "in_progress" });
    expect(screen.getByRole("heading", { level: 1, name: "Writing" })).toBeInTheDocument();
  });

  it("says Untitled Campaign for a failed Campaign with nothing written", () => {
    h1For({ x_post: null, status: "failed", generation_job_status: "failed" });
    expect(screen.getByRole("heading", { level: 1, name: "Untitled Campaign" })).toBeInTheDocument();
  });
});

describe("Edit toggle button", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows Edit button for approved campaign", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />,
      { wrapper },
    );
    expect(screen.getByRole("button", { name: /^edit$/i })).toBeInTheDocument();
  });

  it("does not show Edit button for pending_approval campaign", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "pending_approval" })} />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
  });

  it("does not show Edit button for published campaign", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "published" })} />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
  });
});

describe("Mobile tab strip (Story 22.3)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const X_ONLY = "max-md:[&_[data-social-section]:not([data-social-section=x])]:hidden";
  const HIDE_X = "max-md:[&_[data-social-section=x]]:hidden";

  function panes(container: HTMLElement) {
    return {
      blog: container.querySelector("#approval-pane-blog"),
      image: container.querySelector("#approval-pane-image"),
      social: container.querySelector("#approval-pane-social"),
    };
  }

  function tabNames() {
    return screen.getAllByRole("tab").map((t) => t.textContent);
  }

  it("renders a 4-column md:hidden strip with Blog selected and only the blog pane visible on mobile", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>post</p>" })} />,
      { wrapper },
    );
    const tablist = screen.getByRole("tablist");
    expect(tablist).toHaveClass("md:hidden", "grid", "grid-cols-4", "border-b", "border-[#111111]");
    expect(tabNames()).toEqual(["Blog", "X", "LinkedIn", "Image"]);

    const blogTab = screen.getByRole("tab", { name: "Blog" });
    expect(blogTab).toHaveAttribute("aria-selected", "true");
    expect(blogTab).toHaveAttribute("tabindex", "0");
    expect(blogTab).toHaveAttribute("aria-controls", "approval-pane-blog");
    expect(blogTab).toHaveClass("min-h-[44px]", "font-mono", "uppercase");
    expect(screen.getByRole("tab", { name: "X" })).toHaveAttribute("tabindex", "-1");

    const p = panes(container);
    expect(p.blog).not.toHaveClass("max-md:hidden");
    expect(p.image).toHaveClass("max-md:hidden");
    expect(p.social).toHaveClass("max-md:hidden");
    // Desktop classes untouched.
    expect(p.blog).toHaveClass("lg:col-span-3", "space-y-6");
    expect(p.social).toHaveClass("border", "border-border");
  });

  it("wraps the blog editor in a bounded mobile scroll area", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>post</p>" })} />,
      { wrapper },
    );
    expect(
      container.querySelector(".max-md\\:max-h-\\[60dvh\\].max-md\\:overflow-y-auto"),
    ).not.toBeNull();
  });

  it("X tab shows only the X social section on mobile", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("tab", { name: "X" }));

    expect(screen.getByRole("tab", { name: "X" })).toHaveAttribute("aria-selected", "true");
    const p = panes(container);
    expect(p.social).not.toHaveClass("max-md:hidden");
    expect(p.social).toHaveClass(X_ONLY);
    expect(p.social).not.toHaveClass(HIDE_X);
    expect(p.blog).toHaveClass("max-md:hidden");
    expect(p.image).toHaveClass("max-md:hidden");
  });

  it("LinkedIn tab shows the social pane with the X section hidden", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("tab", { name: "LinkedIn" }));

    const p = panes(container);
    expect(p.social).not.toHaveClass("max-md:hidden");
    expect(p.social).toHaveClass(HIDE_X);
    expect(p.social).not.toHaveClass(X_ONLY);
    expect(p.blog).toHaveClass("max-md:hidden");
    expect(p.image).toHaveClass("max-md:hidden");
  });

  it("Image tab shows only the image pane on mobile and keeps all panes mounted", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("tab", { name: "Image" }));

    const p = panes(container);
    expect(p.image).not.toHaveClass("max-md:hidden");
    expect(p.social).toHaveClass("max-md:hidden");
    expect(p.blog).toHaveClass("max-md:hidden");
    expect(p.blog).toBeInTheDocument();
    expect(p.social).toBeInTheDocument();
  });

  it("omits the Blog tab for social-only campaigns and selects the first available tab", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", linkedin_post: "li post" })} />,
      { wrapper },
    );
    expect(tabNames()).toEqual(["X", "LinkedIn", "Image"]);
    expect(screen.getByRole("tablist")).toHaveClass("grid-cols-3");
    expect(screen.getByRole("tab", { name: "X" })).toHaveAttribute("aria-selected", "true");
  });

  it("omits the Image tab for roadmap social posts", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ roadmap_id: "roadmap-abc", blog_html: null, linkedin_post: "li post" })} />,
      { wrapper },
    );
    expect(tabNames()).toEqual(["X", "LinkedIn"]);
    expect(screen.getByRole("tablist")).toHaveClass("grid-cols-2");
  });

  it("omits the X tab when a social-only campaign has no X post", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", x_post: null, linkedin_post: "li post" })} />,
      { wrapper },
    );
    expect(tabNames()).toEqual(["LinkedIn", "Image"]);
    expect(screen.getByRole("tab", { name: "LinkedIn" })).toHaveAttribute("aria-selected", "true");
  });

  function seededWrapper(platforms: string[]) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), {
      posts: platforms.map((platform) => ({
        platform,
        post_format: "feed",
        available_formats: ["feed", "video"],
        locked: false,
      })),
    });
    return function Seeded({ children }: { children: React.ReactNode }) {
      return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    };
  }

  it("keeps the X and LinkedIn tabs while their legs exist, even with empty text (review item 8)", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({ campaign_type: "social_only", x_post: null, linkedin_post: null })}
      />,
      { wrapper: seededWrapper(["x", "linkedin"]) },
    );
    expect(tabNames()).toEqual(["X", "LinkedIn", "Image"]);
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(props.showXSection).toBe(true);
    expect(props.showLinkedInSection).toBe(true);
  });

  it("reads the post formats only for a social campaign whose posts can change", () => {
    vi.mocked(campaignsApi.getPostFormats).mockClear();
    render(<ApprovalGateClient campaign={makeCampaign({ campaign_type: "blog_full" })} />, { wrapper });
    expect(campaignsApi.getPostFormats).not.toHaveBeenCalled();
    render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", status: "published" })} />,
      { wrapper },
    );
    expect(campaignsApi.getPostFormats).not.toHaveBeenCalled();
    render(<ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only" })} />, { wrapper });
    expect(campaignsApi.getPostFormats).toHaveBeenCalledWith("campaign-123");
  });

  it("passes the editable post sections to the publish footer", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const editorProps = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    act(() => editorProps.onEditableSectionsChange(["x", "instagram"]));
    const panelProps = (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(panelProps.editablePostSections).toEqual(["x", "instagram"]);
  });

  it("switches to the social tab before scrolling to a post section", () => {
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 0;
    });
    const section = document.createElement("div");
    section.id = "post-instagram";
    section.scrollIntoView = vi.fn();
    document.body.appendChild(section);
    try {
      render(<ApprovalGateClient campaign={makeCampaign({ linkedin_post: "li" })} />, { wrapper });
      expect(screen.getByRole("tab", { name: "Blog" })).toHaveAttribute("aria-selected", "true");
      const panelProps = (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
      act(() => panelProps.onGoToPost("instagram"));
      expect(screen.getByRole("tab", { name: "LinkedIn" })).toHaveAttribute("aria-selected", "true");
      expect(section.scrollIntoView).toHaveBeenCalled();
    } finally {
      section.remove();
      raf.mockRestore();
    }
  });

  it("hides an empty X section once the post is read-only", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({ campaign_type: "social_only", status: "published", x_post: null, linkedin_post: "li" })}
      />,
      { wrapper: seededWrapper(["x", "linkedin"]) },
    );
    expect(tabNames()).toEqual(["LinkedIn", "Image"]);
  });

  it("tells the editors whether the Campaign has a featured image (review item 11)", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ image_url: "https://img/a.png" })} />, { wrapper });
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(props.hasFeaturedImage).toBe(true);
    // The preview image stays limited to roadmap posts.
    expect(props.imageUrl).toBeNull();
  });

  it("keeps a non-Post-format X section reachable when there is no X tab", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", x_post: null })} />,
      { wrapper },
    );
    expect(panes(container).social).not.toHaveClass(HIDE_X);
  });

  it("labels the second social tab Social when the campaign has no LinkedIn section", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({ campaign_type: "social_only", linkedin_post: null })}
      />,
      { wrapper },
    );
    expect(tabNames()).toEqual(["X", "Social", "Image"]);
  });

  it("links panes to tabs and keeps the strip sticky with 16px social textareas", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const p = panes(container);
    expect(p.blog).toHaveAttribute("role", "tabpanel");
    expect(p.blog).toHaveAttribute("aria-labelledby", "approval-tab-blog");
    expect(p.image).toHaveAttribute("aria-labelledby", "approval-tab-image");
    expect(p.social).toHaveAttribute("aria-labelledby", "approval-tab-linkedin");
    fireEvent.click(screen.getByRole("tab", { name: "X" }));
    expect(p.social).toHaveAttribute("aria-labelledby", "approval-tab-x");
    expect(p.social).toHaveClass("max-md:[&_textarea]:text-base");
    expect(screen.getByRole("tablist")).toHaveClass("sticky", "top-14", "z-30");
  });

  it("supports arrow, Home and End keys with wraparound and roving focus", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const tab = (name: string) => screen.getByRole("tab", { name });

    tab("Blog").focus();
    fireEvent.keyDown(tab("Blog"), { key: "ArrowLeft" });
    expect(tab("Image")).toHaveAttribute("aria-selected", "true");
    expect(tab("Image")).toHaveFocus();
    expect(tab("Image")).toHaveAttribute("tabindex", "0");
    expect(tab("Blog")).toHaveAttribute("tabindex", "-1");

    fireEvent.keyDown(tab("Image"), { key: "ArrowRight" });
    expect(tab("Blog")).toHaveAttribute("aria-selected", "true");
    expect(tab("Blog")).toHaveFocus();

    fireEvent.keyDown(tab("Blog"), { key: "End" });
    expect(tab("Image")).toHaveFocus();

    fireEvent.keyDown(tab("Image"), { key: "Home" });
    expect(tab("Blog")).toHaveFocus();
    expect(tab("Blog")).toHaveAttribute("aria-selected", "true");
  });
});

describe("Partial-publish retry affordance", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the Partly published badge and per-platform RetryPanel for a partially_published campaign", () => {
    const campaign = makeCampaign({
      status: "partially_published",
      publish_job: {
        id: "job-1",
        attempt_count: 1,
        status: "failed",
        error_details: JSON.stringify({
          x: "success",
          linkedin: "LinkedIn returned 500: service unavailable",
        }),
      },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });

    const header = screen.getByRole("banner");
    expect(within(header).getByText("Partly published").closest("[data-family]")).toHaveAttribute(
      "data-family",
      "partly",
    );
    expect(screen.getByRole("heading", { level: 2, name: "Partly published" })).toBeInTheDocument();
    expect(screen.getByText("Attempt 1 of 3")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /retry publishing to linkedin/i }),
    ).toBeInTheDocument();
  });

  it("does not render the RetryPanel for a fully published campaign", () => {
    const campaign = makeCampaign({
      status: "published",
      publish_job: { id: "job-1", attempt_count: 0, status: "complete", error_details: null },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });

    expect(screen.queryByText("Partly published")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /retry publishing/i }),
    ).not.toBeInTheDocument();
  });
});

describe("Campaign page status (one status set)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function headerBadge() {
    return screen.getByRole("banner").querySelector("[data-family]");
  }

  it("reads Failed with the writing reason under the title when writing failed", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "failed", publish_job: null })} />, { wrapper });

    expect(headerBadge()).toHaveTextContent("Failed");
    expect(headerBadge()).toHaveAttribute("data-family", "problem");
    expect(
      screen.getByText("Writing failed. Delete this Campaign and start a new one from your notes."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Generation Failed/i)).not.toBeInTheDocument();
  });

  it("says publishing failed and points at the retry panel when the publish job has details", () => {
    const campaign = makeCampaign({
      status: "failed",
      publish_job: {
        id: "job-1",
        attempt_count: 1,
        status: "failed",
        error_details: JSON.stringify({ linkedin: "LinkedIn returned 500" }),
      },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });

    expect(headerBadge()).toHaveTextContent("Failed");
    expect(screen.getByText("Publishing failed. See what went wrong and retry below.")).toBeInTheDocument();
  });

  it("says only Publishing failed when the publish job details do not parse", () => {
    const campaign = makeCampaign({
      status: "failed",
      publish_job: { id: "job-1", attempt_count: 1, status: "failed", error_details: "not json" },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });

    expect(screen.getByText("Publishing failed.")).toBeInTheDocument();
  });

  it("reads Failed with the writing reason when a job id is still in the URL but writing failed", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "failed", publish_job: null })} jobIsActive />, {
      wrapper,
    });

    expect(headerBadge()).toHaveTextContent("Failed");
    expect(headerBadge()).toHaveAttribute("data-family", "problem");
    expect(
      screen.getByText("Writing failed. Delete this Campaign and start a new one from your notes."),
    ).toBeInTheDocument();
  });

  it("says only Publishing failed when the publish job details are an empty object", () => {
    const campaign = makeCampaign({
      status: "failed",
      publish_job: { id: "job-1", attempt_count: 1, status: "failed", error_details: "{}" },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });

    expect(screen.getByText("Publishing failed.")).toBeInTheDocument();
    expect(screen.queryByText(/retry below/)).not.toBeInTheDocument();
  });

  it("reads Writing while the generation job is active", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "pending_approval" })} jobIsActive />, {
      wrapper,
    });

    expect(headerBadge()).toHaveTextContent("Writing");
    expect(headerBadge()).toHaveAttribute("data-family", "moving");
  });

  it("reads Scheduled with the time for an approved Campaign with a future scheduled_at", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });

    expect(headerBadge()).toHaveTextContent(/^Scheduled, \w{3} \d{1,2} \w{3}, \d{1,2}:\d{2} (AM|PM)$/);
    expect(headerBadge()).toHaveClass("h-[26px]");
  });

  it("does not show a Pull request open link for a non-web PR URL", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "approved", github_pr_url: "javascript:alert(1)" })} />,
      { wrapper },
    );

    expect(screen.queryByRole("link", { name: /Pull request open/ })).not.toBeInTheDocument();
  });

  it("shows a Pull request open link next to the badge for an approved Campaign with a PR", () => {
    const url = "https://github.com/acme/blog/pull/7";
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", github_pr_url: url })} />, { wrapper });

    const link = screen.getByRole("link", { name: /Pull request open/ });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link).toHaveTextContent("(opens in a new tab)");
    expect(headerBadge()).toHaveTextContent("Approved");
  });
});
