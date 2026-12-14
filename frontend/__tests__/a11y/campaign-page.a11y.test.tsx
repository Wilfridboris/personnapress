import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Campaign, CampaignPostFormatState, MediaItem, VideoAsset } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for the Campaign page. The real
// header, tabs, Media tray, destination cards and publish bar render; only the
// API and TipTap's editing surface are stand-ins.

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/campaigns/campaign-123",
  useSearchParams: () => new URLSearchParams(),
  notFound: vi.fn(),
}));
// The route's server page forwards the session cookie when it fetches the Campaign.
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "session" ? { name, value: "session-token" } : undefined) }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: vi.fn(), showUpgradePrompt: vi.fn() }),
}));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector?: (s: Record<string, unknown>) => unknown) => {
    const state = { activeClientId: "client-456", isInitialized: true, clients: [{ id: "client-456", name: "Acme" }] };
    return selector ? selector(state) : state;
  },
}));

const api = vi.hoisted(() => ({
  posts: [] as unknown[],
  media: [] as unknown[],
  videos: [] as unknown[],
}));

vi.mock("@/lib/api", () => {
  const ok = (value: unknown = {}) => vi.fn().mockResolvedValue(value);
  return {
    campaignsApi: {
      getPostFormats: vi.fn(async () => ({ posts: api.posts })),
      regenerateImage: ok(),
      patchImage: ok(),
      cancelSchedule: ok(),
      reschedule: ok(),
      approve: ok(),
      reject: ok(),
      regenerate: ok(),
      patch: ok(),
      publishNow: ok(),
      publishHeadless: ok(),
      schedule: ok(),
      retryPublish: ok(),
      setPostFormat: ok(),
      setPostInclusion: ok(),
      setPostContent: ok(),
      retryClipCopy: ok(),
      regenerateDocument: ok(),
    },
    campaignMediaApi: {
      list: vi.fn(async () => ({ items: api.media })),
      upload: ok(),
      remove: ok(),
      setSelection: ok(),
      patchAlt: ok(),
    },
    campaignVideosApi: {
      list: vi.fn(async () => ({
        items: api.videos,
        upload_limits: {
          max_bytes: 1_000_000_000,
          containers: ["mov", "mp4"],
          container_summary: "MP4 or MOV",
          mime_types: ["video/mp4", "video/quicktime"],
          extensions: [".mov", ".mp4"],
          max_items: 5,
        },
        formats: [],
      })),
      startUpload: ok(),
      confirm: ok(),
      remove: ok(),
    },
    subscriptionsApi: { getMe: ok({ plan_limits: { image_gens: 3 }, image_gen_used: 1 }) },
    imagesApi: { upload: ok() },
    clientsApi: { get: ok({ id: "client-456", name: "Acme" }) },
    publishingApi: {
      listConnections: ok({
        items: [
          { platform: "instagram", connected: true, account_identifier: "acme.studio" },
          { platform: "linkedin", connected: true, account_identifier: "Acme" },
          { platform: "x", connected: true, account_identifier: "@acme" },
          { platform: "facebook_page", connected: true, account_identifier: "Acme page" },
        ],
      }),
      publishGitHub: ok(),
    },
    jobsApi: { get: ok({ id: "job-1", status: "complete" }) },
    fetchAPI: ok({ items: [] }),
    APIError: class APIError extends Error {
      code: string;
      status: number;
      constructor(message: string, code = "ERROR", status = 0) {
        super(message);
        this.code = code;
        this.status = status;
      }
    },
  };
});

const mockChain = new Proxy({}, { get: (_t, key) => (key === "run" ? vi.fn() : () => mockChain) });
const mockEditor = {
  chain: () => mockChain,
  isActive: () => false,
  can: () => ({ undo: () => true }),
  getHTML: () => "<p>Body</p>",
  getAttributes: () => ({}),
  isEmpty: false,
  destroy: vi.fn(),
  on: vi.fn(),
  off: vi.fn(),
  commands: { setContent: vi.fn() },
  setEditable: vi.fn(),
  state: { selection: { from: 0 }, doc: { nodeAt: () => null } },
};
vi.mock("@tiptap/react", () => ({
  useEditor: () => mockEditor,
  useEditorState: ({ selector }: { selector: (ctx: { editor: typeof mockEditor }) => unknown }) =>
    selector({ editor: mockEditor }),
  EditorContent: () => (
    <div role="textbox" aria-multiline="true" aria-label="Article text" contentEditable suppressContentEditableWarning>
      <p>Body</p>
    </div>
  ),
}));
vi.mock("@tiptap/starter-kit", () => ({ default: { configure: () => ({}) } }));
vi.mock("@tiptap/extension-link", () => ({ default: { configure: () => ({}) } }));
vi.mock("@tiptap/extension-image", () => ({ default: { configure: () => ({}) } }));

import CampaignDetailPage from "@/app/(app)/campaigns/[id]/page";
import { AppMain } from "@/components/layout/AppShell";

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "campaign-123",
    client_id: "client-456",
    brain_dump: "Spring launch notes",
    blog_html: "<h1>Spring launch</h1><p>We spent three months rebuilding the studio.</p>",
    x_post: "Spring launch is here.",
    linkedin_post: "We spent three months rebuilding the studio.",
    image_url: "https://cdn/featured.png",
    image_alt: "The new studio",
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
    instagram_caption: "Spring is here.",
    facebook_post: null,
    threads_post: null,
    ...overrides,
  };
}

function leg(platform: string, extra: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform,
    post_format: "feed",
    available_formats: ["feed"],
    publishable_formats: ["feed"],
    locked: false,
    status: "pending",
    media_refs: [],
    included: true,
    format_limits: [{ post_format: "feed" }],
    validation: { valid: true, messages: [] },
    ...extra,
  };
}

const image: MediaItem = {
  id: "img-1",
  url: "https://cdn/img-1.png",
  alt: "Studio front",
  media_type: "image",
  position: 0,
  created_at: "2026-12-01T00:00:00",
};
const video: VideoAsset = {
  id: "vid-1",
  status: "ready",
  url: "https://cdn/vid-1.mp4",
  filename: "vid-1.mp4",
  created_at: "2026-12-01T00:00:00",
  expires_at: null,
  metadata: {
    duration_seconds: 24,
    width: 1080,
    height: 1920,
    rotation: 0,
    container: "mp4",
    video_codec: "h264",
    audio_codec: "aac",
    frame_rate: 30,
    byte_size: 1,
    has_audio: true,
  },
  fits: [],
};

/** The real route: its async server page (fetching this Campaign), inside the app's <main>. */
async function renderPage(campaign: Campaign) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(campaign), { status: 200, headers: { "Content-Type": "application/json" } })),
  );
  const page = await CampaignDetailPage({
    params: Promise.resolve({ id: campaign.id }),
    searchParams: Promise.resolve({}),
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppMain>{page}</AppMain>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

beforeEach(() => {
  Object.defineProperty(globalThis, "CSS", {
    value: { supports: vi.fn().mockReturnValue(false), escape: (s: string) => s },
    writable: true,
    configurable: true,
  });
  api.media = [image];
  api.videos = [video];
  api.posts = [
    leg("instagram", {
      post_format: "reel",
      available_formats: ["feed", "carousel", "story", "reel"],
      publishable_formats: ["feed", "carousel", "story", "reel"],
      media_refs: ["vid-1"],
      format_limits: [
        { post_format: "feed" },
        { post_format: "carousel", media_limits: { min_items: 2, max_items: 10 } },
        { post_format: "story", media_limits: { min_items: 1, max_items: 1 } },
        { post_format: "reel" },
      ],
    }),
    leg("linkedin", { validation: { valid: false, messages: ["Add post text."] } }),
    leg("x"),
    leg("facebook_page", { included: false }),
  ];
});

describe("Campaign page a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("with an article and destination cards, in Needs review", async () => {
    const { container } = await renderPage(makeCampaign());
    await screen.findAllByRole("region", { name: "Instagram" });
    expect(screen.getByRole("region", { name: "Campaign" })).toBeInTheDocument();
    expect(screen.getAllByText("Needs review").length).toBeGreaterThan(0);
    expect(container.querySelector("[data-publish-bar]")).not.toBeNull();
    await expectNoSeriousViolations(container);
  });

  it("posts only, approved and scheduled", async () => {
    const at = new Date(Date.now() + 2 * 86_400_000).toISOString();
    const { container } = await renderPage(
      makeCampaign({ campaign_type: "social_only", blog_html: null, status: "approved", scheduled_at: at }),
    );
    await screen.findAllByRole("region", { name: "LinkedIn" });
    expect(screen.getAllByText("Scheduled").length).toBeGreaterThan(0);
    await expectNoSeriousViolations(container);
  });

  it("partly published, with a failed post", async () => {
    api.posts = [
      leg("x", { status: "published", locked: true, permalink: "https://x.com/acme/status/1", published_at: "2026-07-02T09:00:00" }),
      leg("linkedin", { status: "failed", publish_error: "LinkedIn refused the post: reconnect LinkedIn and retry." }),
    ];
    const { container } = await renderPage(
      makeCampaign({
        campaign_type: "social_only",
        blog_html: null,
        status: "partially_published",
        publish_job: { id: "job-1", attempt_count: 1, status: "failed", error_details: "{}" },
      }),
    );
    await screen.findAllByRole("region", { name: "LinkedIn" });
    expect(screen.getAllByText("Partly published").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/LinkedIn refused the post/).length).toBeGreaterThan(0);
    await expectNoSeriousViolations(container);
  });

  it("published, read-only", async () => {
    api.posts = [leg("x", { status: "published", locked: true, permalink: "https://x.com/acme/status/1" })];
    const { container } = await renderPage(makeCampaign({ status: "published" }));
    await screen.findAllByRole("region", { name: "X" });
    expect(screen.getByText("This campaign has been published.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("empty media tray", async () => {
    api.media = [];
    api.videos = [];
    const { container } = await renderPage(makeCampaign({ image_url: null, image_alt: null }));
    await screen.findAllByRole("region", { name: "X" });
    expect((await screen.findAllByText(/^No media yet\./)).length).toBeGreaterThan(0);
    await expectNoSeriousViolations(container);
  });
});
