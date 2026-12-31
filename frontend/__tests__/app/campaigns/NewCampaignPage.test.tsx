import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import NewCampaignPage from "@/app/(app)/campaigns/new/page";

const mockCreate = vi.hoisted(() => vi.fn());
const mockPush = vi.hoisted(() => vi.fn());

const mockSearch = vi.hoisted(() => ({ value: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mockSearch.value),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>{children}</a>
  ),
}));

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({
    clients: [{ id: "client-1", name: "Test Client", brand_voice_profile: null, brand_voice_profile_status: null }],
    activeClientId: "client-1",
    isInitialized: true,
  }),
}));

const mockShowUpgradePrompt = vi.hoisted(() => vi.fn());
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { showUpgradePrompt: (message: string) => void }) => unknown) =>
    selector({ showUpgradePrompt: mockShowUpgradePrompt }),
}));

vi.mock("@/lib/api", () => ({
  campaignsApi: { create: mockCreate },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  APIError: class APIError extends Error {
    code: string;
    constructor(message: string, code = "UNKNOWN") {
      super(message);
      this.code = code;
    }
  },
}));

vi.mock("@/components/campaigns/VoiceBrainDump", () => ({
  VoiceBrainDump: () => null,
}));

vi.mock("@/components/campaigns/LengthSelector", () => ({
  LengthSelector: () => <div data-testid="length-selector" />,
}));

vi.mock("@/components/campaigns/TemplateSelector", () => ({
  TemplateSelector: () => <div data-testid="template-selector" />,
}));

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

describe("NewCampaignPage — Story 3.29 assist-mode integration", () => {
  beforeEach(() => {
    mockCreate.mockResolvedValue({ campaign_id: "camp-1", job_id: "job-1" });
    mockCreate.mockClear();
    mockPush.mockClear();
  });

  it("switches brain-dump placeholder to finished-draft copy when Assist mode is selected", () => {
    render(<NewCampaignPage />, { wrapper });
    fireEvent.click(screen.getByRole("radio", { name: /assist my writing/i }));
    expect(
      screen.getByPlaceholderText(/paste the post you already wrote/i)
    ).toBeInTheDocument();
  });

  it("sends generation_mode in create payload for social_only campaign (not null)", async () => {
    render(<NewCampaignPage />, { wrapper });
    fireEvent.click(screen.getByRole("radio", { name: "Posts only" }));
    const textarea = document.querySelector("textarea")!;
    fireEvent.change(textarea, { target: { value: "A".repeat(25) } });
    fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0][0]).toMatchObject({
      campaign_type: "social_only",
      generation_mode: "generate",
    });
  });

  it("does not null generation_mode for social_only (regression guard pre-3.29)", async () => {
    render(<NewCampaignPage />, { wrapper });
    fireEvent.click(screen.getByRole("radio", { name: "Posts only" }));
    const textarea = document.querySelector("textarea")!;
    fireEvent.change(textarea, { target: { value: "B".repeat(25) } });
    fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0][0].generation_mode).not.toBeNull();
  });

  it.each([
    ["type=blog_full", "Article and posts"],
    ["type=social_only", "Posts only"],
    ["type=unknown", "Article and posts"],
    ["", "Article and posts"],
  ])("chooses the content type from ?%s", (search, chosen) => {
    mockSearch.value = search;
    try {
      render(<NewCampaignPage />, { wrapper });
      const group = screen.getByRole("radiogroup", { name: "Content type" });
      expect(within(group).getByRole("radio", { name: chosen })).toHaveAttribute("aria-checked", "true");
    } finally {
      mockSearch.value = "";
    }
  });

  it("follows a new ?type while the page stays mounted", () => {
    mockSearch.value = "type=social_only";
    try {
      const { rerender } = render(<NewCampaignPage />, { wrapper });
      const group = screen.getByRole("radiogroup", { name: "Content type" });
      expect(within(group).getByRole("radio", { name: "Posts only" })).toHaveAttribute("aria-checked", "true");
      mockSearch.value = "type=blog_full";
      rerender(<NewCampaignPage />);
      expect(within(group).getByRole("radio", { name: "Article and posts" })).toHaveAttribute("aria-checked", "true");
    } finally {
      mockSearch.value = "";
    }
  });

  it("keeps an explicit ?type when a saved notes draft is restored", () => {
    mockSearch.value = "type=social_only";
    const key = "personnapress:brain-dump-draft:client-1";
    localStorage.setItem(
      key,
      JSON.stringify({
        brainDump: "Notes from last time, long enough.",
        targetKeyword: "",
        supportingKeywords: "",
        targetAudience: "",
        targetLength: "600-1000",
        articleTemplate: "standard",
        generationMode: "generate",
        // Older drafts may carry a type; the address wins.
        campaignType: "blog_full",
        savedAt: new Date().toISOString(),
      }),
    );
    try {
      render(<NewCampaignPage />, { wrapper });
      fireEvent.click(screen.getByRole("button", { name: "Restore" }));
      expect(document.querySelector("textarea")!.value).toBe("Notes from last time, long enough.");
      const group = screen.getByRole("radiogroup", { name: "Content type" });
      expect(within(group).getByRole("radio", { name: "Posts only" })).toHaveAttribute("aria-checked", "true");
    } finally {
      localStorage.removeItem(key);
      mockSearch.value = "";
    }
  });

  it("shows the campaign limit as an act alert with See plans", async () => {
    const { APIError } = await import("@/lib/api");
    mockCreate.mockRejectedValueOnce(
      new APIError("You have used all 10 campaigns this month.", "CAMPAIGN_LIMIT_EXCEEDED"),
    );
    render(<NewCampaignPage />, { wrapper });
    const textarea = document.querySelector("textarea")!;
    fireEvent.change(textarea, { target: { value: "C".repeat(25) } });
    fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));

    const message = await screen.findByText("You have used all 10 campaigns this month.");
    // The kit InlineAlert (act tone: highlighter fill), not a red box.
    expect(message.closest(".bg-highlighter")).not.toBeNull();
    expect(screen.queryByRole("link", { name: "Upgrade your plan" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute(
      "href",
      "/account#choose-plan",
    );
  });

  it.each([["TRIAL_EXPIRED"], ["PAYMENT_DUE"], ["PLAN_CANCELED"]])(
    "shows the server's message and refetches the plan on a %s refusal",
    async (code) => {
      const { APIError } = await import("@/lib/api");
      const msg = "Your plan is canceled. To create campaigns, choose a plan.";
      mockCreate.mockRejectedValueOnce(new APIError(msg, code, 403));
      mockShowUpgradePrompt.mockClear();
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const invalidate = vi.spyOn(qc, "invalidateQueries");
      render(
        <QueryClientProvider client={qc}>
          <NewCampaignPage />
        </QueryClientProvider>,
      );
      const textarea = document.querySelector("textarea")!;
      fireEvent.change(textarea, { target: { value: "D".repeat(25) } });
      fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));

      await waitFor(() => expect(mockShowUpgradePrompt).toHaveBeenCalledWith(msg));
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["subscription"] });
      expect(mockPush).not.toHaveBeenCalled();
    },
  );

  it("makes the article-only block inert when posts only is selected", () => {
    const { container } = render(<NewCampaignPage />, { wrapper });
    expect(container.querySelector(".overflow-hidden[inert]")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Posts only" }));
    expect(container.querySelector(".overflow-hidden[inert]")).not.toBeNull();
    expect(container.querySelector(".overflow-hidden[aria-hidden]")).toBeNull();
  });

  it("names the content type choices and moves focus with arrows without choosing", () => {
    render(<NewCampaignPage />, { wrapper });
    const group = screen.getByRole("radiogroup", { name: "Content type" });
    const article = within(group).getByRole("radio", { name: "Article and posts" });
    const posts = within(group).getByRole("radio", { name: "Posts only" });
    expect(article).toHaveAttribute("aria-checked", "true");
    expect(article).toHaveAccessibleDescription(
      "An article, a post for each connected platform and a featured image."
    );
    expect(group).toHaveClass("grid");
    article.focus();
    fireEvent.keyDown(article, { key: "ArrowRight" });
    expect(posts).toHaveFocus();
    expect(posts).toHaveAttribute("aria-checked", "false");
    expect(article).toHaveAttribute("aria-checked", "true");
    fireEvent.keyDown(posts, { key: " " });
    expect(posts).toHaveAttribute("aria-checked", "true");
  });
});

describe("NewCampaignPage notes names (Epic 34 s14)", () => {
  it("does not promise YouTube, which takes a video and never the written text (Story 32-5)", async () => {
    const { publishingApi } = await import("@/lib/api");
    vi.mocked(publishingApi.listConnections).mockResolvedValueOnce({
      items: [{ platform: "linkedin", connected: true }, { platform: "youtube", connected: true }],
      linkedin_org_posting_enabled: false,
    });
    render(<NewCampaignPage />, { wrapper });
    expect(await screen.findByText("LinkedIn")).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/youtube/i);
  });

  it("titles the page and labels the field with notes", () => {
    render(<NewCampaignPage />, { wrapper });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Write from my notes");
    expect(screen.getByLabelText("Your notes")).toBe(screen.getByRole("textbox", { name: "Your notes" }));
    expect(screen.getByText("Your notes", { selector: "label" })).toBeVisible();
  });
});

describe("NewCampaignPage mobile UX (Story 22.2)", () => {
  it("lays the page out as a dvh flex column on mobile", () => {
    render(<NewCampaignPage />, { wrapper });
    expect(screen.getByTestId("brain-dump-page")).toHaveClass(
      "max-w-2xl",
      "mx-auto",
      "max-md:min-h-[calc(100dvh-7.5rem)]",
      "max-md:flex",
      "max-md:flex-col",
    );
  });

  it("uses 16px text on mobile for the textarea and text inputs", () => {
    const { container } = render(<NewCampaignPage />, { wrapper });
    const textarea = screen.getByRole("textbox", { name: "Your notes" });
    expect(textarea).toHaveClass("text-sm", "max-md:text-base");
    const inputs = container.querySelectorAll('input[type="text"], input:not([type]), input[type="search"], input[type="url"]');
    expect(inputs.length).toBeGreaterThan(0);
    inputs.forEach((input) => expect(input).toHaveClass("text-sm", "max-md:text-base"));
  });

  it("pins the submit area to the bottom on mobile with a paper background", () => {
    render(<NewCampaignPage />, { wrapper });
    const area = screen.getByTestId("brain-dump-submit-area");
    expect(area).toHaveClass("max-md:sticky", "max-md:bottom-[var(--kb-offset,0px)]", "max-md:mt-auto", "max-md:bg-paper");
    expect(area.style.getPropertyValue("--kb-offset")).toBe("0px");
    expect(screen.getByRole("button", { name: /generate campaign/i })).toHaveClass("w-full", "md:w-auto");
    expect(area).toContainElement(screen.getByRole("button", { name: /generate campaign/i }));
    expect(screen.getByTestId("brain-dump-page").lastElementChild).toBe(area);
  });

  it("keeps the character counter rendered directly under the textarea", () => {
    render(<NewCampaignPage />, { wrapper });
    const textarea = screen.getByRole("textbox", { name: "Your notes" });
    fireEvent.change(textarea, { target: { value: "Hello world" } });
    const counter = screen.getByText(/characters$/);
    expect(textarea.nextElementSibling).toBe(counter);
    expect(counter).toHaveTextContent("11 /");
    expect(screen.getByTestId("brain-dump-submit-area")).not.toContainElement(counter);
  });

  it("gives the back link a 44px mobile floor", () => {
    render(<NewCampaignPage />, { wrapper });
    expect(screen.getByRole("link", { name: "Back to Content" })).toHaveClass("min-h-11");
  });
});

describe("NewCampaignPage tips disclosure", () => {
  it("keeps the closed tips panel hidden and out of the accessibility tree", () => {
    render(<NewCampaignPage />, { wrapper });
    const toggle = screen.getByRole("button", { name: "Tips for better results" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const panel = document.getElementById(toggle.getAttribute("aria-controls")!);
    expect(panel).toHaveAttribute("hidden");
    expect(screen.queryByText(/Mention tools or platforms by name/)).not.toBeVisible();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveAccessibleName("Tips for better results");
    expect(panel).not.toHaveAttribute("hidden");
  });
});
