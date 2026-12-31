import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { cleanup, render, screen, fireEvent, act, within, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { ApprovalGateClient } from "@/app/(app)/campaigns/[id]/ApprovalGateClient";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { ApprovalPanel } from "@/app/(app)/campaigns/[id]/approval-panel";
import { MediaTray } from "@/components/campaigns/MediaTray";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { APIError, campaignsApi, jobsApi } from "@/lib/api";
import { useSaveTracker } from "@/lib/saveTracker";
import type { Campaign } from "@/lib/types";

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const mockRefresh = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: mockRefresh }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

const mockAddToast = vi.fn();
const mockUpgrade = vi.fn();

vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: mockAddToast, settleToasts: vi.fn(), showUpgradePrompt: mockUpgrade }),
}));

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => undefined,
}));

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    regenerateImage: vi.fn(),
    patchImage: vi.fn(),
    getPostFormats: vi.fn().mockResolvedValue({ posts: [] }),
    cancelSchedule: vi.fn(),
    reschedule: vi.fn(),
    // A look at the server that fails leaves what the page knows.
    get: vi.fn().mockRejectedValue(new Error("offline")),
  },
  imagesApi: { upload: vi.fn() },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  jobsApi: { get: vi.fn().mockResolvedValue({ id: "copy-1", status: "complete" }) },
  APIError: class APIError extends Error {
    constructor(
      message: string,
      readonly code = "ERROR",
      readonly status = 0,
    ) {
      super(message);
    }
  },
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

vi.mock("@/components/campaigns/MediaTray", () => ({
  MediaTray: vi.fn(() => <div data-testid="media-tray" />),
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

function editorsProps() {
  return (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
}

describe("No Edit toggle (s24)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("has no Edit button, and the posts and article are editable in Needs review, Approved, Failed and Partly published", () => {
    for (const status of ["pending_approval", "approved", "failed", "partially_published"] as const) {
      const { unmount } = render(
        <ApprovalGateClient
          campaign={makeCampaign({
            status,
            blog_html: "<p>a</p>",
            publish_job:
              status === "failed" || status === "partially_published"
                ? { id: "job-1", attempt_count: 1, status: "failed", error_details: "{}" }
                : null,
          })}
        />,
        { wrapper },
      );
      expect(screen.queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
      expect(editorsProps().readOnly).toBe(false);
      expect((BlogEditor as unknown as ReturnType<typeof vi.fn>).mock.calls.length).toBeGreaterThan(0);
      unmount();
      vi.clearAllMocks();
    }
  });

  it("keeps a Scheduled Campaign editable", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });
    expect(editorsProps().readOnly).toBe(false);
  });

  it("makes the posts read-only when published, rejected, publishing or when writing failed", () => {
    const cases: Partial<Campaign>[] = [
      { status: "published" },
      { status: "rejected" },
      { status: "failed", publish_job: null },
      {
        status: "approved",
        publish_job: { id: "job-1", attempt_count: 0, status: "in_progress", error_details: null },
      },
    ];
    for (const overrides of cases) {
      const { unmount } = render(<ApprovalGateClient campaign={makeCampaign(overrides)} />, { wrapper });
      expect(editorsProps().readOnly).toBe(true);
      unmount();
    }
  });

  it("hands the last publish job to the cards for their Retry", () => {
    const job = { id: "job-1", attempt_count: 2, status: "failed", error_details: '{"linkedin":"boom"}' };
    render(<ApprovalGateClient campaign={makeCampaign({ status: "partially_published", publish_job: job })} />, {
      wrapper,
    });
    expect(editorsProps().publishJob).toEqual(job);
    expect(typeof editorsProps().onRetrySettled).toBe("function");
  });
});

describe("Re-review after an edit (s24, D5)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const inTwoDays = () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000);
    at.setSeconds(0, 0);
    return at;
  };

  it("names the edited post, keeps the time and turns the badge to Needs review", () => {
    const at = inTwoDays();
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at.toISOString() })} />,
      { wrapper },
    );
    expect(screen.getByRole("banner").querySelector("[data-family]")).toHaveTextContent(/^Scheduled, /);
    act(() => editorsProps().onPostSaved("linkedin", "pending_approval"));
    const alert = screen.getByText(/^You changed the LinkedIn post/).closest("[role=status]");
    expect(alert).not.toBeNull();
    expect(alert).toHaveTextContent(
      /^You changed the LinkedIn post, so this Campaign needs review again\. It stays scheduled for \w{3} \d{1,2} \w{3} \d{4}, \d{1,2}:\d{2} (AM|PM), but will not go out until you approve it\.$/,
    );
    expect(screen.getByRole("banner").querySelector("[data-family]")).toHaveTextContent("Needs review");
  });

  it("leaves out the schedule sentence when the Campaign had no time", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    act(() => editorsProps().onPostSaved("facebook_page", "pending_approval"));
    expect(
      screen.getByText("You changed the Facebook post, so this Campaign needs review again."),
    ).toBeInTheDocument();
  });

  it("counts the posts when one save changed several covers (Story 36-8b)", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    act(() => editorsProps().onPostSaved("instagram", "pending_approval", 3));
    expect(
      screen.getByText("You changed the covers of 3 posts, so this Campaign needs review again."),
    ).toBeInTheDocument();
  });

  it("names the article when the article changed", () => {
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "approved", blog_html: "<p>a</p>" })} />,
      { wrapper },
    );
    const blogProps = (BlogEditor as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    act(() => blogProps.onSaved({ status: "pending_approval" }));
    expect(screen.getByText("You changed the article, so this Campaign needs review again.")).toBeInTheDocument();
  });

  it("shows no alert for an edit in Needs review", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "pending_approval" })} />, { wrapper });
    act(() => editorsProps().onPostSaved("linkedin", "pending_approval"));
    expect(screen.queryByText(/needs review again/)).not.toBeInTheDocument();
  });

  it("says a held Campaign changed after approval on a reload", () => {
    const at = inTwoDays();
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "pending_approval", scheduled_at: at.toISOString() })} />,
      { wrapper },
    );
    expect(
      screen.getByText(
        /^This Campaign changed after approval, so it needs review again\. It stays scheduled for .+, but will not go out until you approve it\.$/,
      ),
    ).toBeInTheDocument();
  });
});

describe("Campaign page header (s17, Kit 4.5)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("draws the back link, the title, the status and the source line in one PageHeader", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({ blog_html: "<h1>Spring launch</h1>" })}
        back={{ href: "/campaigns", label: "Back to Content" }}
      />,
      { wrapper },
    );
    const header = screen.getByRole("banner");
    expect(within(header).getByRole("link", { name: "Back to Content" })).toHaveAttribute("href", "/campaigns");
    expect(within(header).getByRole("heading", { level: 1, name: "Spring launch" })).toBeInTheDocument();
    expect(header.querySelector("[data-family]")).toHaveTextContent("Needs review");
    expect(within(header).getByText("From notes, 1 Jul")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("names a clip as the source", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          origin: { type: "clip", clip_id: "c", recording_id: "r", title: "Keynote", copy_job_id: null },
          roadmap_id: "roadmap-1",
        })}
      />,
      { wrapper },
    );
    expect(screen.getByText("From a clip, 1 Jul")).toBeInTheDocument();
  });

  it("names media as the source (batch 10)", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          campaign_type: "social_only",
          origin: { type: "media", platforms: ["instagram"], item_count: 2, copy_job_id: null },
        })}
      />,
      { wrapper },
    );
    expect(screen.getByText("From media, 1 Jul")).toBeInTheDocument();
  });

  it("names Plan My Week as the source", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ roadmap_id: "roadmap-1" })} />, { wrapper });
    expect(screen.getByText("From Plan My Week, 1 Jul")).toBeInTheDocument();
  });

  it("reads a naive server time as UTC", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ created_at: "2026-12-03T12:00:00" })} />, { wrapper });
    expect(screen.getByText("From notes, 3 Dec")).toBeInTheDocument();
  });

  it("puts Change time and Unschedule in the header of a Scheduled Campaign", async () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    vi.mocked(campaignsApi.cancelSchedule).mockResolvedValueOnce({ campaign_id: "campaign-123", status: "approved" });
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });
    const header = screen.getByRole("banner");
    const change = within(header).getByRole("button", { name: "Change time" });
    fireEvent.click(change);
    expect(change).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Tomorrow 9 AM")).toBeInTheDocument();
    fireEvent.click(within(header).getByRole("button", { name: "Unschedule" }));
    await waitFor(() => expect(campaignsApi.cancelSchedule).toHaveBeenCalledWith("campaign-123"));
    await waitFor(() => expect(header.querySelector("[data-family]")).toHaveTextContent(/^Approved$/));
  });

  it("changes the time from the header", async () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    vi.mocked(campaignsApi.reschedule).mockResolvedValueOnce({ job_id: "j", scheduled_at: at });
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });
    fireEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Change time" }));
    fireEvent.click(screen.getByText("Tomorrow 9 AM"));
    fireEvent.click(screen.getByRole("button", { name: "Save time" }));
    // The wait names its own action, not "Scheduling".
    expect(screen.getByText("Saving time")).toBeInTheDocument();
    await waitFor(() => expect(campaignsApi.reschedule).toHaveBeenCalledWith("campaign-123", expect.any(String)));
  });

  it("offers only Unschedule on a held Campaign", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    render(<ApprovalGateClient campaign={makeCampaign({ status: "pending_approval", scheduled_at: at })} />, {
      wrapper,
    });
    const header = screen.getByRole("banner");
    expect(within(header).getByRole("button", { name: "Unschedule" })).toBeInTheDocument();
    expect(within(header).queryByRole("button", { name: "Change time" })).not.toBeInTheDocument();
  });

  describe("with a Blog that has its own time", () => {
    const DAY = 24 * 60 * 60 * 1000;
    const inDays = (days: number) => new Date(Date.now() + days * DAY).toISOString();
    const show = (overrides: Partial<Campaign>) => {
      render(<ApprovalGateClient campaign={makeCampaign({ article_id: "a1", article_status: "hidden", ...overrides })} />, {
        wrapper,
      });
      const header = screen.getByRole("banner");
      return {
        header,
        badge: () => header.querySelector("[data-family]"),
        button: (name: string) => within(header).getByRole("button", { name }),
      };
    };

    beforeEach(() => {
      vi.mocked(campaignsApi.cancelSchedule).mockReset();
      vi.mocked(campaignsApi.reschedule).mockReset();
      mockAddToast.mockClear();
      mockUpgrade.mockClear();
    });

    it("names the Blog when only the Blog is scheduled, and keeps the posts out of Scheduled", async () => {
      vi.mocked(campaignsApi.cancelSchedule).mockResolvedValueOnce({ campaign_id: "campaign-123", status: "approved" });
      const { badge, button } = show({ status: "approved", article_scheduled_at: inDays(2) });
      expect(badge()).toHaveTextContent(/^Scheduled, /);
      expect(editorsProps().campaignStatus.key).toBe("approved");
      expect(screen.getByText("Scheduled in the Blog. Content edits go here.")).toBeInTheDocument();
      // Its time is changed in the publish bar, where the posts can get one too (36-6b).
      expect(button("Change Blog time")).toHaveAttribute("aria-controls", "campaign-change-times");
      fireEvent.click(button("Unschedule Blog"));
      await waitFor(() => expect(badge()).toHaveTextContent(/^Approved$/));
      expect(screen.getByText("Hidden in the Blog. Content edits go here.")).toBeInTheDocument();
    });

    it("moves both when the times are the same, and says Unschedule cancels both", () => {
      const at = inDays(2);
      const { button } = show({ status: "approved", scheduled_at: at, article_scheduled_at: at });
      fireEvent.click(button("Change time"));
      expect(screen.getByText("The posts and the Blog both move to the time you choose.")).toBeInTheDocument();
      expect(button("Unschedule posts and Blog")).toBeInTheDocument();
    });

    it("moves only the posts when the times differ, and links to the article for the Blog's", () => {
      const { button } = show({
        status: "approved",
        scheduled_at: new Date(2099, 0, 5, 9, 0).toISOString(),
        article_scheduled_at: new Date(2099, 0, 7, 9, 0).toISOString(),
      });
      fireEvent.click(button("Change times"));
      expect(
        screen.getByText(/Only the posts move\. The Blog keeps its time, Wed 7 Jan 2099, 9:00 AM\./),
      ).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Change it in the article" })).toHaveAttribute("href", "/articles/a1");
      expect(button("Unschedule posts and Blog")).toBeInTheDocument();
    });

    it("fills Change time from a naive server time, and sends the exact time chosen", async () => {
      const naive = (d: Date) => d.toISOString().replace(".000Z", "");
      vi.mocked(campaignsApi.reschedule).mockResolvedValueOnce({ job_id: null, scheduled_at: "2099-01-06T09:00:00" });
      const { button } = show({
        status: "published",
        // The posts' old time is not the one that moves.
        scheduled_at: naive(new Date(2099, 0, 1, 8, 0)),
        article_scheduled_at: naive(new Date(2099, 0, 5, 9, 0)),
      });
      fireEvent.click(button("Change Blog time"));
      fireEvent.click(screen.getByRole("button", { name: "Custom" }));
      const input = screen.getByLabelText("Schedule date and time");
      expect(input).toHaveValue("2099-01-05T09:00");
      fireEvent.change(input, { target: { value: "2099-01-06T10:30" } });
      fireEvent.click(screen.getByRole("button", { name: "Save time" }));
      await waitFor(() =>
        expect(campaignsApi.reschedule).toHaveBeenCalledWith("campaign-123", new Date(2099, 0, 6, 10, 30).toISOString()),
      );
    });

    it("says what is out and what waits once the posts are published", () => {
      const { badge, button } = show({ status: "published", article_scheduled_at: new Date(2099, 0, 5, 9, 0).toISOString() });
      expect(badge()).toHaveTextContent(/^Published$/);
      expect(
        screen.getByText("The posts are published. The Blog is scheduled for Mon 5 Jan 2099, 9:00 AM."),
      ).toBeInTheDocument();
      expect(button("Change Blog time")).toBeInTheDocument();
      expect(button("Unschedule Blog")).toBeInTheDocument();
    });

    it("still counts a passed Blog time as waiting, and offers Unschedule", () => {
      const { badge, button } = show({ status: "approved", article_scheduled_at: inDays(-1) });
      expect(badge()).toHaveTextContent(/^Scheduled$/);
      expect(button("Unschedule Blog")).toBeInTheDocument();
      fireEvent.click(button("Change Blog time"));
      // A passed time is not offered again.
      expect(screen.queryByText(/Will publish:/)).toBeNull();
    });

    it("does not promise a held Campaign goes out when its time has passed", () => {
      show({ status: "pending_approval", article_scheduled_at: inDays(-1) });
      expect(screen.getByText(/The Blog's time, .+, has passed\. Approving now does not publish it/)).toBeInTheDocument();
      expect(screen.queryByText(/stays scheduled/)).toBeNull();
    });

    it("holds a Campaign with only the Blog scheduled, with its time and only Unschedule", () => {
      const { header, button } = show({ status: "pending_approval", article_scheduled_at: inDays(2) });
      expect(screen.getByText(/The Blog stays scheduled for .+ will not go out until you approve/)).toBeInTheDocument();
      expect(button("Unschedule Blog")).toBeInTheDocument();
      expect(within(header).queryByRole("button", { name: /Change/ })).toBeNull();
    });

    it("says why the Blog lost its time, and nothing when it was unscheduled by hand", () => {
      show({ status: "approved", article_unscheduled_reason: "time_passed" });
      expect(screen.getByText(/its time passed before you approved/)).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Open the article" })).toHaveAttribute("href", "/articles/a1");
      cleanup();
      show({ status: "approved", article_unscheduled_reason: "by_hand" });
      expect(screen.queryByText(/its time passed/)).toBeNull();
    });

    it.each([
      ["NOT_SCHEDULED", 400],
      ["NOT_FOUND", 404],
      ["ALREADY_PUBLISHED", 409],
    ])("shows what is true now after a refusal: %s", async (code, status) => {
      vi.mocked(campaignsApi.cancelSchedule).mockRejectedValueOnce(new APIError("Nothing is scheduled.", code, status));
      mockRefresh.mockClear();
      const { button } = show({ status: "approved", article_scheduled_at: inDays(2) });
      fireEvent.click(button("Unschedule Blog"));
      await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Nothing is scheduled.", "error"));
      expect(mockRefresh).toHaveBeenCalled();
    });

    it("says what happened when everything went out before Unschedule was pressed", async () => {
      vi.mocked(campaignsApi.cancelSchedule).mockRejectedValueOnce(
        new APIError("Nothing is scheduled for this Campaign.", "NOT_FOUND", 404),
      );
      vi.mocked(campaignsApi.get).mockResolvedValueOnce(makeCampaign({ status: "published", article_status: "published" }));
      mockRefresh.mockClear();
      const at = inDays(1);
      const { button } = show({ status: "approved", scheduled_at: at, article_scheduled_at: at });
      fireEvent.click(button("Unschedule posts and Blog"));
      await waitFor(() =>
        expect(mockAddToast).toHaveBeenCalledWith("Too late to unschedule. This Campaign is already published.", "info"),
      );
      expect(mockAddToast).toHaveBeenCalledTimes(1);
      expect(mockRefresh).toHaveBeenCalled();
    });

    it("holds the Blog back at once after Unschedule Blog, and not after both were unscheduled", async () => {
      const reason = () => vi.mocked(ApprovalPanel).mock.lastCall![0].campaign.article_unscheduled_reason ?? null;
      vi.mocked(campaignsApi.cancelSchedule).mockResolvedValue({ campaign_id: "campaign-123", status: "approved" });
      const alone = show({ status: "approved", article_scheduled_at: inDays(2) });
      fireEvent.click(alone.button("Unschedule Blog"));
      await waitFor(() => expect(reason()).toBe("by_hand"));
      cleanup();
      const at = inDays(2);
      const both = show({ status: "approved", scheduled_at: at, article_scheduled_at: at });
      fireEvent.click(both.button("Unschedule posts and Blog"));
      await waitFor(() => expect(both.badge()).toHaveTextContent(/^Approved$/));
      expect(reason()).toBeNull();
    });

    it("says that a post being sent cannot be stopped", async () => {
      vi.mocked(campaignsApi.cancelSchedule).mockResolvedValueOnce({
        campaign_id: "campaign-123",
        status: "approved",
        publishing: true,
      });
      const at = inDays(2);
      const { button } = show({ status: "approved", scheduled_at: at, article_scheduled_at: at });
      fireEvent.click(button("Unschedule posts and Blog"));
      await waitFor(() =>
        expect(mockAddToast).toHaveBeenCalledWith(
          "A post is being sent now and cannot be stopped. Everything else is unscheduled.",
          "info",
        ),
      );
      expect(vi.mocked(ApprovalPanel).mock.lastCall![0].campaign.article_unscheduled_reason).toBe("by_hand");
    });

    it("opens the upgrade prompt when the plan refuses", async () => {
      vi.mocked(campaignsApi.reschedule).mockRejectedValueOnce(new APIError("Payment due.", "PAYMENT_DUE", 403));
      const at = inDays(2);
      const { button } = show({ status: "approved", scheduled_at: at });
      fireEvent.click(button("Change time"));
      fireEvent.click(screen.getByText("Tomorrow 9 AM"));
      fireEvent.click(screen.getByRole("button", { name: "Save time" }));
      await waitFor(() => expect(mockUpgrade).toHaveBeenCalledWith("Payment due."));
      expect(mockAddToast).not.toHaveBeenCalled();
    });
  });

  describe("a page that stays open while the Campaign goes out", () => {
    const comeBack = () =>
      act(async () => {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    const waiting = () =>
      makeCampaign({ status: "approved", scheduled_at: new Date(Date.now() + 60 * 60 * 1000).toISOString() });
    afterEach(() => {
      focusManager.setFocused(undefined);
      vi.mocked(SocialPostEditors).mockImplementation(() => null);
    });

    it("reads the Campaign on coming back, and shows what is true now", async () => {
      vi.mocked(campaignsApi.get).mockResolvedValueOnce(makeCampaign({ status: "published" }));
      render(<ApprovalGateClient campaign={waiting()} />, { wrapper });
      mockRefresh.mockClear();
      await comeBack();
      expect(campaignsApi.get).toHaveBeenCalledWith("campaign-123");
      expect(mockRefresh).toHaveBeenCalledTimes(1);
    });

    it("keeps text that was not saved, says so, and leaves the choice to the person", async () => {
      vi.mocked(SocialPostEditors).mockImplementation(function Unsaved() {
        const tracker = useSaveTracker();
        useEffect(() => tracker.fail("post-text-x", async () => false), [tracker]);
        return null;
      });
      vi.mocked(campaignsApi.get).mockResolvedValueOnce(makeCampaign({ status: "published" }));
      render(<ApprovalGateClient campaign={waiting()} />, { wrapper });
      mockRefresh.mockClear();
      await comeBack();
      expect(screen.getByText("This Campaign changed while you were writing.")).toBeInTheDocument();
      expect(screen.getByText(/^It is now Published\. Some of your text is not saved\./)).toBeInTheDocument();
      expect(mockRefresh).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Show the new state" }));
      expect(mockRefresh).toHaveBeenCalledTimes(1);
    });
  });

  it("offers no schedule actions without a schedule", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    expect(screen.queryByRole("button", { name: "Unschedule" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change time" })).not.toBeInTheDocument();
  });

  it("shows the notes under the header", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} notes={<p>Origin note</p>} />, { wrapper });
    const header = screen.getByRole("banner");
    const note = screen.getByText("Origin note");
    expect(header.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("Campaign page tabs (s17, Kit 6.1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    // @ts-expect-error jsdom has no matchMedia; a test may add one.
    delete window.matchMedia;
  });

  function useMobileWidth() {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })) as unknown as typeof window.matchMedia;
  }

  function panes(container: HTMLElement) {
    return {
      article: container.querySelector("#campaign-pane-article"),
      media: container.querySelector("#campaign-pane-media"),
      posts: container.querySelector("#campaign-pane-posts"),
    };
  }

  const tabsOf = (prefix: string) =>
    screen.getAllByRole("tab").filter((t) => t.id.startsWith(`${prefix}-tab-`));
  const desktopTabNames = () => tabsOf("campaign").map((t) => t.textContent);
  const mobileTabNames = () => tabsOf("campaign-mobile").map((t) => t.textContent);
  const mobileTab = (name: string) => tabsOf("campaign-mobile").find((t) => t.textContent === name)!;
  const desktopTab = (name: string) => tabsOf("campaign").find((t) => t.textContent === name)!;

  function reportSections(sections: string[]) {
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    act(() => props.onVisibleSectionsChange(sections));
  }

  it("shows a social-only Campaign's posts with no desktop tabs", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", linkedin_post: "li" })} />,
      { wrapper },
    );
    expect(desktopTabNames()).toEqual([]);
    const p = panes(container);
    expect(p.article).toBeNull();
    expect(p.posts).not.toHaveClass("md:hidden");
    expect(p.posts).not.toHaveAttribute("role");
  });

  it("shows Article and Posts (n) on desktop when the Campaign has an article", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />,
      { wrapper },
    );
    reportSections(["x", "linkedin", "instagram", "threads"]);
    expect(desktopTabNames()).toEqual(["Article", "Posts (4)"]);
    expect(desktopTab("Article")).toHaveAttribute("aria-selected", "true");
    const p = panes(container);
    expect(p.article).not.toHaveClass("md:hidden");
    expect(p.posts).toHaveClass("md:hidden");
    expect(p.posts).toHaveAttribute("aria-labelledby", "campaign-tab-posts");

    fireEvent.click(desktopTab("Posts (4)"));
    expect(p.article).toHaveClass("md:hidden");
    expect(p.posts).not.toHaveClass("md:hidden");
    // Both stay mounted.
    expect(p.article).toBeInTheDocument();
  });

  it("keeps the media slot above the tabs on desktop and outside any tab panel", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const media = panes(container).media!;
    expect(media).not.toHaveClass("md:hidden");
    expect(media).not.toHaveAttribute("role");
    const desktopList = desktopTab("Article").closest("[role=tablist]")!;
    expect(media.compareDocumentPosition(desktopList) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("gives every included platform its own mobile tab, in page order", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, { wrapper });
    reportSections(["x", "linkedin", "instagram", "facebook", "threads"]);
    expect(mobileTabNames()).toEqual(["Article", "Media", "X", "LinkedIn", "Instagram", "Facebook", "Threads"]);
  });

  it("shows Media then the Meta platforms for a Meta-only Campaign at 375px", () => {
    useMobileWidth();
    render(
      <ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only", x_post: null })} />,
      { wrapper },
    );
    reportSections(["instagram", "facebook", "threads"]);
    expect(mobileTabNames()).toEqual(["Media", "Instagram", "Facebook", "Threads"]);
    // Opens on the first post.
    expect(mobileTab("Instagram")).toHaveAttribute("aria-selected", "true");
    const list = mobileTab("Instagram").closest("[role=tablist]")!;
    expect(list).toHaveClass("overflow-x-auto");
  });

  it("shows only the chosen platform's section on mobile, with the other panes mounted but hidden", () => {
    useMobileWidth();
    const { container } = render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, {
      wrapper,
    });
    reportSections(["x", "linkedin", "facebook"]);
    const p = panes(container);
    expect(mobileTab("Article")).toHaveAttribute("aria-selected", "true");
    expect(p.posts).toHaveClass("max-md:hidden");

    fireEvent.click(mobileTab("Facebook"));
    expect(p.posts).not.toHaveClass("max-md:hidden");
    expect(p.posts).toHaveClass("max-md:[&_[data-social-section]:not([data-social-section=facebook])]:hidden");
    expect(p.posts).toHaveAttribute("role", "tabpanel");
    expect(p.posts).toHaveAttribute("aria-labelledby", "campaign-mobile-tab-facebook");
    expect(p.article).toHaveClass("max-md:hidden");
    expect(p.media).toHaveClass("max-md:hidden");
    expect(p.posts).toHaveClass("max-md:[&_textarea]:text-base");

    fireEvent.click(mobileTab("Media"));
    expect(p.media).not.toHaveClass("max-md:hidden");
    expect(p.media).toHaveAttribute("aria-labelledby", "campaign-mobile-tab-media");
    expect(p.posts).toHaveClass("max-md:hidden");
  });

  it("keeps the mobile tab list sticky under the top bar", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const wrapperEl = mobileTab("Media").closest("[data-sticky-bar]")!;
    expect(wrapperEl).toHaveClass("sticky", "top-[var(--app-header-height)]", "z-30", "md:hidden");
    expect(wrapperEl).toHaveAttribute("data-sticky-bar", "top");
  });

  it("leaves room below the sections for the measured publish bar (WCAG 2.4.11)", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const sections = container.querySelector(".space-y-8")!;
    // The clearance follows --sticky-bottom, so a publish bar that wraps on a phone
    // (about 290px at 375px with five destinations) never covers the last controls.
    expect(sections).toHaveClass("pb-[max(6rem,calc(var(--sticky-bottom,0px)+2rem))]");
    expect(sections).not.toHaveClass("pb-24");
  });

  it("shows Media for a Plan My Week social post too, with the tray in it (s18)", () => {
    const { container } = render(
      <ApprovalGateClient campaign={makeCampaign({ roadmap_id: "roadmap-abc", blog_html: null, linkedin_post: "li post" })} />,
      { wrapper },
    );
    reportSections(["x", "linkedin"]);
    expect(mobileTabNames()).toEqual(["Media", "X", "LinkedIn"]);
    expect(within(panes(container).media as HTMLElement).getByTestId("media-tray")).toBeInTheDocument();
    const editorProps = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(editorProps.imageUrl).toBeUndefined();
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

  it("keeps the X and LinkedIn sections while their legs exist, even with empty text (review item 8)", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({ campaign_type: "social_only", x_post: null, linkedin_post: null })}
      />,
      { wrapper: seededWrapper(["x", "linkedin"]) },
    );
    expect(mobileTabNames()).toEqual(["Media", "X", "LinkedIn"]);
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(props.showXSection).toBe(true);
    expect(props.showLinkedInSection).toBe(true);
  });

  it("reads the post formats for every Campaign: they say which cards are included (s20)", () => {
    vi.mocked(campaignsApi.getPostFormats).mockClear();
    render(<ApprovalGateClient campaign={makeCampaign({ campaign_type: "blog_full" })} />, { wrapper });
    expect(campaignsApi.getPostFormats).toHaveBeenCalledWith("campaign-123");
  });

  it("keeps a tab for every card but counts only included cards in Posts (n) (s20)", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), {
      posts: ["x", "linkedin", "instagram"].map((platform) => ({
        platform,
        post_format: "feed",
        available_formats: ["feed"],
        locked: false,
        included: platform !== "instagram",
      })),
    });
    render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={qc}>{children}</QueryClientProvider>
      ),
    });
    reportSections(["x", "linkedin", "instagram"]);
    expect(desktopTabNames()).toEqual(["Article", "Posts (2)"]);
    expect(mobileTabNames()).toEqual(["Article", "Media", "X", "LinkedIn", "Instagram"]);
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(props.clientId).toBe(makeCampaign().client_id);
  });

  it("a YouTube card has its own mobile tab, and that tab shows only its post", () => {
    const { container } = render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, { wrapper });
    reportSections(["x", "youtube"]);
    expect(mobileTabNames()).toEqual(["Article", "Media", "X", "YouTube"]);
    fireEvent.click(mobileTab("YouTube"));
    expect(mobileTab("YouTube")).toHaveAttribute("aria-selected", "true");
    expect(panes(container).posts).not.toHaveClass("max-md:hidden");
    expect(panes(container).posts).toHaveClass("max-md:[&_[data-social-section]:not([data-social-section=youtube])]:hidden");
  });

  it("tells the posts about a YouTube channel also when the Campaign cannot change and has no other text", async () => {
    const { publishingApi } = await import("@/lib/api");
    vi.mocked(publishingApi.listConnections).mockResolvedValueOnce({ items: [{ platform: "youtube", connected: true }] } as never);
    render(<ApprovalGateClient campaign={makeCampaign({ status: "published" })} />, { wrapper });
    await waitFor(() => expect(editorsProps().metaContext).toEqual({ youtube: true }));
    expect(editorsProps().readOnly).toBe(true);
  });

  it("an edit that sends the Campaign back to review is known to the publish buttons at once", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    const panelProps = () => (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    const { isBackInReview } = panelProps();
    expect(isBackInReview()).toBe(false);
    act(() => {
      editorsProps().onPostSaved("youtube", "pending_approval");
      // Before the page is drawn again.
      expect(isBackInReview()).toBe(true);
    });
    expect(editorsProps().isBackInReview()).toBe(true);
    act(() => panelProps().onOptimisticStatus("approved"));
    expect(isBackInReview()).toBe(false);
  });

  it("passes the editable post sections to the publish footer", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    const editorProps = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    act(() => editorProps.onEditableSectionsChange(["x", "instagram"]));
    const panelProps = (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(panelProps.editablePostSections).toEqual(["x", "instagram"]);
  });

  it("selects Posts and the platform's tab before scrolling to a post", () => {
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 0;
    });
    const section = document.createElement("div");
    section.id = "post-facebook";
    section.scrollIntoView = vi.fn();
    document.body.appendChild(section);
    try {
      const { container } = render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, {
        wrapper,
      });
      reportSections(["x", "linkedin", "facebook"]);
      expect(desktopTab("Article")).toHaveAttribute("aria-selected", "true");
      expect(mobileTab("Article")).toHaveAttribute("aria-selected", "true");
      const panelProps = (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
      act(() => panelProps.onGoToPost("facebook_page"));
      expect(desktopTab("Posts (3)")).toHaveAttribute("aria-selected", "true");
      expect(mobileTab("Facebook")).toHaveAttribute("aria-selected", "true");
      expect(panes(container).posts).not.toHaveClass("md:hidden");
      expect(section.scrollIntoView).toHaveBeenCalled();
    } finally {
      section.remove();
      raf.mockRestore();
    }
  });

  it("tells the editors whether the Campaign has a featured image (review item 11)", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ image_url: "https://img/a.png" })} />, { wrapper });
    const props = (SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
    expect(props.hasFeaturedImage).toBe(true);
    // The image shows in the Media tray, not inside the posts.
    expect(props.imageUrl).toBeUndefined();
  });

  const trayProps = () => (MediaTray as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];

  it("puts the Media tray in the media slot with the featured image and the shown platforms (s18)", () => {
    const { container } = render(
      <ApprovalGateClient
        campaign={makeCampaign({ blog_html: "<p>a</p>", image_url: "https://img/a.png", image_alt: "Desk", image_regen_count: 2 })}
        jobIsActive
        jobErrorDetails="image generation failed"
      />,
      { wrapper },
    );
    reportSections(["x", "facebook"]);
    expect(within(panes(container).media as HTMLElement).getByTestId("media-tray")).toBeInTheDocument();
    expect(trayProps()).toMatchObject({
      campaignId: "campaign-123",
      hasArticle: true,
      featuredUrl: "https://img/a.png",
      featuredAlt: "Desk",
      imageRegenCount: 2,
      readOnly: false,
      includedPlatforms: ["x", "facebook_page"],
      isGenerating: true,
      jobErrorDetails: "image generation failed",
    });
  });

  it("makes the tray read-only on a published Campaign, and says a social Campaign has no article", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "published" })} />, { wrapper });
    expect(trayProps().readOnly).toBe(true);
    render(<ApprovalGateClient campaign={makeCampaign({ campaign_type: "social_only" })} />, { wrapper });
    expect(trayProps()).toMatchObject({ readOnly: false, hasArticle: false });
  });

  it("keeps the tray editable on an approved Campaign (no Edit toggle, s24)", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    expect(trayProps()).toMatchObject({ readOnly: false, altEditable: true });
  });

  it("keeps the tray editable on a scheduled Campaign (an edit sends it back to review)", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });
    expect(trayProps()).toMatchObject({ readOnly: false, altEditable: true });
  });

  it("keeps the tray read-only on a published or rejected Campaign", () => {
    for (const status of ["published", "rejected"] as const) {
      const { unmount } = render(<ApprovalGateClient campaign={makeCampaign({ status })} />, { wrapper });
      expect(trayProps().readOnly).toBe(true);
      unmount();
    }
  });

  it("keeps the tray read-only, alt text included, while the Campaign is publishing", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          status: "pending_approval",
          publish_job: { id: "job-1", attempt_count: 0, status: "in_progress", error_details: null },
        })}
      />,
      { wrapper },
    );
    expect(trayProps()).toMatchObject({ readOnly: true, altEditable: false });
  });

  it("keeps the tray read-only on a failed Campaign whose posts cannot change", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "failed", publish_job: null })} />, { wrapper });
    expect(trayProps().readOnly).toBe(true);
  });

  it("falls back to the first platform tab and the top of the posts when the platform has no tab", () => {
    useMobileWidth();
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 0;
    });
    const scrolled = vi.fn();
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = scrolled;
    try {
      const { container } = render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, {
        wrapper,
      });
      reportSections(["x", "linkedin"]);
      const panelProps = (ApprovalPanel as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0];
      act(() => panelProps.onGoToPost("threads"));
      expect(mobileTab("X")).toHaveAttribute("aria-selected", "true");
      expect(desktopTab("Posts (2)")).toHaveAttribute("aria-selected", "true");
      expect(scrolled).toHaveBeenCalled();
      expect(scrolled.mock.contexts[0]).toBe(panes(container).posts);
    } finally {
      HTMLElement.prototype.scrollIntoView = original;
      raf.mockRestore();
    }
  });

  it("passes a featured image chosen in the tray on to the posts", () => {
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    expect((SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0].hasFeaturedImage).toBe(false);
    act(() => trayProps().onFeaturedChange("https://img/new.png", null));
    expect((SocialPostEditors as unknown as ReturnType<typeof vi.fn>).mock.calls.at(-1)![0].hasFeaturedImage).toBe(true);
    expect(trayProps().featuredUrl).toBe("https://img/new.png");
  });

  it("moves between mobile tabs with the arrow keys", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ blog_html: "<p>a</p>" })} />, { wrapper });
    reportSections(["x"]);
    mobileTab("Article").focus();
    fireEvent.keyDown(mobileTab("Article"), { key: "ArrowRight" });
    expect(mobileTab("Media")).toHaveAttribute("aria-selected", "true");
    expect(mobileTab("Media")).toHaveFocus();
    fireEvent.keyDown(mobileTab("Media"), { key: "End" });
    expect(mobileTab("X")).toHaveFocus();
  });
});

describe("Partial-publish retry affordance", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the Partly published badge and leaves Retry to the cards (no Retry panel)", () => {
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
    expect(screen.queryByRole("heading", { level: 2, name: "Partly published" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /retry/i })).not.toBeInTheDocument();
    expect(editorsProps().campaignStatus).toEqual({ key: "partly_published" });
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

  it("says publishing failed and points at the posts when the publish job has platform results", () => {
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
    expect(
      screen.getByText("Publishing failed. Each post below says what went wrong and what to do next."),
    ).toBeInTheDocument();
  });

  it("asks to check instead of saying Failed when the only open results are unknown", () => {
    const campaign = makeCampaign({
      status: "failed",
      publish_job: {
        id: "job-1",
        attempt_count: 1,
        status: "failed",
        error_details: JSON.stringify({ linkedin: "outcome_unknown", x: "success" }),
      },
      unknown_result_platforms: ["linkedin"],
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });
    expect(
      screen.getByText(
        "PersonPress does not know if the LinkedIn post is live. Check it, then choose It is live or Post again anyway.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Publishing failed/)).toBeNull();
    expect(headerBadge()).toHaveTextContent("May be live");
  });

  it("opens at the post named in the address once its card shows, on its heading", async () => {
    window.history.replaceState(null, "", "/campaigns/campaign-123#post-linkedin");
    vi.mocked(SocialPostEditors).mockImplementation(((props: { onVisibleSectionsChange?: (s: string[]) => void }) => (
      <>
        <button onClick={() => props.onVisibleSectionsChange?.(["x", "linkedin"])}>cards</button>
        <section id="post-linkedin">
          <h3 tabIndex={-1}>LinkedIn</h3>
          <button>It is live</button>
        </section>
      </>
    )) as never);
    const scroll = vi.fn();
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = scroll;
    try {
      render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
      expect(scroll).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("cards"));
      await waitFor(() => expect(screen.getByText("LinkedIn", { selector: "section h3" })).toHaveFocus());
      expect(scroll).toHaveBeenCalledTimes(1);
      // Once: a later change of the cards does not take the person back.
      screen.getByText("cards").focus();
      fireEvent.click(screen.getByText("cards"));
      await new Promise((resolve) => setTimeout(resolve, 60));
      expect(scroll).toHaveBeenCalledTimes(1);
    } finally {
      HTMLElement.prototype.scrollIntoView = original;
      window.history.replaceState(null, "", "/");
      vi.mocked(SocialPostEditors).mockImplementation((() => null) as never);
    }
  });

  it("names every unknown post next to a real failure, on a published Campaign too", () => {
    const publish_job = {
      id: "job-1",
      attempt_count: 1,
      status: "failed",
      error_details: JSON.stringify({ linkedin: "outcome_unknown", threads: "Threads returned 500" }),
    };
    const unknown_result_platforms = ["linkedin", "x"];
    const both =
      "PersonPress does not know if these posts are live: LinkedIn, X. " +
      "Check each one, then choose It is live or Post again anyway.";
    const { unmount } = render(
      <ApprovalGateClient campaign={makeCampaign({ status: "failed", publish_job, unknown_result_platforms })} />,
      { wrapper },
    );
    expect(screen.getByText(both)).toBeInTheDocument();
    expect(screen.getByText(/^Publishing failed\./)).toBeInTheDocument();
    unmount();
    render(
      <ApprovalGateClient campaign={makeCampaign({ status: "published", publish_job, unknown_result_platforms })} />,
      { wrapper },
    );
    expect(screen.getByText(both)).toBeInTheDocument();
  });

  it("names only It is live when none of them can be posted again", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          status: "failed",
          publish_job: { id: "job-1", attempt_count: 3, status: "failed", error_details: '{"x":"outcome_unknown"}' },
          unknown_result_platforms: ["x"],
        })}
      />,
      { wrapper },
    );
    expect(
      screen.getByText("PersonPress does not know if the X post is live. Check it. If it is there, choose It is live."),
    ).toBeInTheDocument();
  });

  it.each([
    ["the other WordPress is connected", [{ platform: "wordpress", connected: true }], true],
    ["no WordPress is connected", [{ platform: "wordpress", connected: false }], false],
  ])("promises Post again anyway only with an account to post to: %s", async (_, items, offered) => {
    const { publishingApi } = await import("@/lib/api");
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items } as never);
    try {
      render(
        <ApprovalGateClient
          campaign={makeCampaign({
            status: "partially_published",
            publish_job: { id: "job-1", attempt_count: 1, status: "failed", error_details: '{"wordpress-com":"outcome_unknown","x":"success"}' },
            unknown_result_platforms: ["wordpress-com"],
          })}
        />,
        { wrapper },
      );
      await waitFor(() => expect(publishingApi.listConnections).toHaveBeenCalled());
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(
        screen.getByText(
          `PersonPress does not know if the WordPress.com post is live. ${
            offered ? "Check it, then choose It is live or Post again anyway." : "Check it. If it is there, choose It is live."
          }`,
        ),
      ).toBeInTheDocument();
    } finally {
      vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [] } as never);
    }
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

  it("adds the publish job's own reason to the header failure line", () => {
    const campaign = makeCampaign({
      status: "failed",
      publish_failure_reason: "The publish could not start. Try again.",
      publish_job: { id: "job-1", attempt_count: 1, status: "failed", error_details: '{"general":"boom"}' },
    });
    render(<ApprovalGateClient campaign={campaign} />, { wrapper });
    expect(screen.getByText("Publishing failed. The publish could not start. Try again.")).toBeInTheDocument();
  });

  it("reads Writing while the generation job is active", () => {
    render(<ApprovalGateClient campaign={makeCampaign({ status: "pending_approval" })} jobIsActive />, {
      wrapper,
    });

    expect(headerBadge()).toHaveTextContent("Writing");
    expect(headerBadge()).toHaveAttribute("data-family", "moving");
  });

  it("reads Writing while the copy job of a media Campaign writes the post text (batch 10)", async () => {
    vi.mocked(jobsApi.get).mockResolvedValue({ id: "copy-1", status: "in_progress" } as never);
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          campaign_type: "social_only",
          x_post: null,
          origin: { type: "media", platforms: ["instagram"], item_count: 1, copy_job_id: "copy-1" },
        })}
      />,
      { wrapper },
    );
    expect(headerBadge()).toHaveTextContent("Writing");
    await waitFor(() => expect(jobsApi.get).toHaveBeenCalledWith("copy-1"));
    expect(headerBadge()).toHaveTextContent("Writing");
    // The post cards get the same status.
    const props = vi.mocked(SocialPostEditors).mock.calls.at(-1)?.[0];
    expect(props?.campaignStatus).toEqual({ key: "writing" });
  });

  it("reads Writing while the copy job of a clip Campaign writes the post text", async () => {
    vi.mocked(jobsApi.get).mockResolvedValue({ id: "clip-copy-1", status: "pending" } as never);
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          campaign_type: "social_only",
          x_post: null,
          origin: { type: "clip", clip_id: "c", recording_id: "r", title: "Keynote", copy_job_id: "clip-copy-1" },
        })}
      />,
      { wrapper },
    );
    await waitFor(() => expect(jobsApi.get).toHaveBeenCalledWith("clip-copy-1"));
    expect(headerBadge()).toHaveTextContent("Writing");
    expect(vi.mocked(SocialPostEditors).mock.calls.at(-1)?.[0]?.campaignStatus).toEqual({ key: "writing" });
  });

  it("reads Needs review once the copy job has ended", async () => {
    vi.mocked(jobsApi.get).mockResolvedValue({ id: "copy-1", status: "failed" } as never);
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          campaign_type: "social_only",
          x_post: null,
          origin: { type: "media", platforms: ["instagram"], item_count: 1, copy_job_id: "copy-1" },
        })}
      />,
      { wrapper },
    );
    await waitFor(() => expect(headerBadge()).toHaveTextContent("Needs review"));
  });

  it("does not watch the copy job once the post text is there", () => {
    render(
      <ApprovalGateClient
        campaign={makeCampaign({
          campaign_type: "social_only",
          x_post: "Written",
          origin: { type: "media", platforms: ["x"], item_count: 1, copy_job_id: "copy-1" },
        })}
      />,
      { wrapper },
    );
    expect(headerBadge()).toHaveTextContent("Needs review");
    expect(jobsApi.get).not.toHaveBeenCalled();
  });

  it("reads Scheduled with the time for an approved Campaign with a future scheduled_at", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    render(<ApprovalGateClient campaign={makeCampaign({ status: "approved", scheduled_at: at })} />, { wrapper });

    expect(headerBadge()).toHaveTextContent(/^Scheduled, \w{3} \d{1,2} \w{3} \d{4}, \d{1,2}:\d{2} (AM|PM)$/);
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

describe("Back from a sign-in started on the Campaign page (s32)", () => {
  afterEach(() => {
    window.history.pushState({}, "", "/");
  });

  it("toasts what was connected once and drops the value from the URL", async () => {
    mockAddToast.mockClear();
    window.history.pushState({}, "", "/campaigns/campaign-123?connected=linkedin&tab=posts");
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("LinkedIn is connected.", "success"));
    expect(window.location.pathname + window.location.search).toBe("/campaigns/campaign-123?tab=posts");
  });

  it("drops an unknown value without a toast", async () => {
    mockAddToast.mockClear();
    window.history.pushState({}, "", "/campaigns/campaign-123?connected=%3Cb%3E");
    render(<ApprovalGateClient campaign={makeCampaign()} />, { wrapper });
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(mockAddToast).not.toHaveBeenCalledWith(expect.stringContaining("connected"), "success");
  });
});
