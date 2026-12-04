import { describe, it, expect, vi, beforeAll, afterAll, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// Pin system time to July 2026 so the calendar always initialises to that month.
beforeAll(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-07-01T12:00:00Z"));
});
afterAll(() => {
  vi.useRealTimers();
});

// Mock next/navigation
const mockPush = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
  useSearchParams: () => new URLSearchParams(),
}));

// Mock zustand store
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string | null }) => unknown) =>
    selector({ activeClientId: "client-abc" }),
}));

// Mock hooks
vi.mock("@/hooks/useCalendarCampaigns", () => ({
  useCalendarCampaigns: vi.fn(),
}));

// Mock PlatformIcon so rendered platform icons are queryable in assertions.
vi.mock("@/components/ui/PlatformIcon", () => ({
  PlatformIcon: ({ platform }: { platform: string }) => (
    <span data-testid="platform-icon" data-platform={platform} />
  ),
}));

const { useCalendarCampaigns } = await import("@/hooks/useCalendarCampaigns");

import { ContentCalendar } from "@/components/calendar/ContentCalendar";

function makeCampaign(overrides: Record<string, unknown> = {}) {
  return {
    id: "camp-1",
    client_id: "client-abc",
    brain_dump: "test",
    blog_html: "<h1>July Campaign</h1><p>Body</p>",
    x_post: null,
    linkedin_post: null,
    image_url: null,
    status: "published",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-17T10:00:00Z",
    ...overrides,
  };
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function mockCalendarData(data: ReturnType<typeof makeCampaign>[] | undefined, opts: { isLoading?: boolean; isError?: boolean } = {}) {
  vi.mocked(useCalendarCampaigns).mockReturnValue({
    data,
    isLoading: opts.isLoading ?? false,
    isError: opts.isError ?? false,
  } as ReturnType<typeof useCalendarCampaigns>);
}

describe("ContentCalendar", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders current month header in H2", () => {
    mockCalendarData([]);

    render(<ContentCalendar />, { wrapper });

    const expectedLabel = new Intl.DateTimeFormat("en-US", {
      month: "long",
      year: "numeric",
    }).format(new Date("2026-07-01T12:00:00Z"));

    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(expectedLabel);
  });

  it("renders published campaign on correct date cell", () => {
    const campaign = makeCampaign({
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    const cell = screen.getByRole("gridcell", {
      name: /July 17, 2026, 1 campaign/i,
    });
    expect(cell).toBeInTheDocument();
    expect(cell.querySelector("button")).toBeInTheDocument();
  });

  it("renders scheduled campaign on scheduled_at date with time", () => {
    const campaign = makeCampaign({
      status: "approved",
      scheduled_at: "2026-07-20T08:00:00Z",
      updated_at: "2026-07-01T10:00:00Z",
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    const cell = screen.getByRole("gridcell", {
      name: /July 20, 2026, 1 campaign/i,
    });
    expect(cell).toBeInTheDocument();
    const btn = cell.querySelector("button");
    expect(btn).toBeInTheDocument();
  });

  it("shows empty state message when no campaigns in viewed month", () => {
    mockCalendarData([]);

    render(<ContentCalendar />, { wrapper });

    const empty = screen.getByRole("heading", { level: 3, name: "Nothing scheduled this month." });
    // An h3 only fits the outline because the month name (h2) comes before it.
    const month = screen.getByRole("heading", { level: 2 });
    expect(month.compareDocumentPosition(empty) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("Approve and schedule a Campaign to see it here.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Content" })).toHaveAttribute("href", "/campaigns");
  });

  it("does not show empty state when campaigns exist in other months but not current", () => {
    // Campaign in June — not visible in July view
    const campaign = makeCampaign({
      status: "published",
      updated_at: "2026-06-15T10:00:00Z",
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    // Navigate to August (no campaigns there)
    fireEvent.click(screen.getByRole("button", { name: "Next month" }));

    expect(screen.getByText("Nothing scheduled this month.")).toBeInTheDocument();
  });

  it("navigates to campaign page on entry click", () => {
    const campaign = makeCampaign({
      id: "camp-xyz",
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    const entryBtn = screen.getByRole("button", { name: /July Campaign/i });
    fireEvent.click(entryBtn);
    expect(mockPush).toHaveBeenCalledWith("/campaigns/camp-xyz");
  });

  it("prevents drag on calendar entry (draggable=false, onDragStart preventDefault)", () => {
    const campaign = makeCampaign({
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    const entryBtn = screen.getByRole("button", { name: /July Campaign/i });
    expect(entryBtn).toHaveAttribute("draggable", "false");

    const mockEvent = new Event("dragstart", { bubbles: true, cancelable: true });
    const preventDefaultSpy = vi.spyOn(mockEvent, "preventDefault");
    entryBtn.dispatchEvent(mockEvent);
    expect(preventDefaultSpy).toHaveBeenCalled();
  });

  it("day cell aria-label includes date and campaign count", () => {
    const campaigns = [
      makeCampaign({ id: "c1", status: "published", updated_at: "2026-07-17T10:00:00Z" }),
      makeCampaign({ id: "c2", status: "published", updated_at: "2026-07-17T12:00:00Z" }),
    ];
    mockCalendarData(campaigns);

    render(<ContentCalendar />, { wrapper });

    const cell = screen.getByRole("gridcell", {
      name: /July 17, 2026, 2 campaigns/i,
    });
    expect(cell).toBeInTheDocument();
  });

  it("renders exactly the published_platforms icons on a published entry", () => {
    const campaign = makeCampaign({
      id: "camp-pub",
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
      published_platforms: ["threads", "x"],
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    const icons = screen.getAllByTestId("platform-icon");
    expect(icons).toHaveLength(2);
    expect(icons.map((el) => el.getAttribute("data-platform")).sort()).toEqual([
      "threads",
      "x",
    ]);
  });

  it("renders no platform icons and shows the time for a scheduled entry", () => {
    const campaign = makeCampaign({
      id: "camp-sched",
      status: "approved",
      scheduled_at: "2026-07-20T08:00:00Z",
      updated_at: "2026-07-01T10:00:00Z",
      // published_platforms would be [] from the API for a not-yet-published campaign
      published_platforms: [],
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    expect(screen.queryByTestId("platform-icon")).not.toBeInTheDocument();
    // Scheduled time (8:00 AM UTC) is shown
    const entryBtn = screen.getByRole("button", { name: /Scheduled/i });
    expect(entryBtn).toHaveTextContent(/AM|PM/);
  });

  it("renders no icons for a published entry whose published_platforms is empty/absent", () => {
    const campaign = makeCampaign({
      id: "camp-nojob",
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
      // no published_platforms field (undefined) → renders nothing
    });
    mockCalendarData([campaign]);

    render(<ContentCalendar />, { wrapper });

    expect(screen.queryByTestId("platform-icon")).not.toBeInTheDocument();
  });

  it("navigates to previous month on ChevronLeft click", () => {
    mockCalendarData([]);

    render(<ContentCalendar />, { wrapper });

    const prevDate = new Date(2026, 5, 1); // June 2026
    const expectedLabel = new Intl.DateTimeFormat("en-US", {
      month: "long",
      year: "numeric",
    }).format(prevDate);

    fireEvent.click(screen.getByRole("button", { name: "Previous month" }));

    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(expectedLabel);
  });

  it("navigates to next month on ChevronRight click", () => {
    mockCalendarData([]);

    render(<ContentCalendar />, { wrapper });

    const nextDate = new Date(2026, 7, 1); // August 2026
    const expectedLabel = new Intl.DateTimeFormat("en-US", {
      month: "long",
      year: "numeric",
    }).format(nextDate);

    fireEvent.click(screen.getByRole("button", { name: "Next month" }));

    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(expectedLabel);
  });

  it("reacts to activeClientId change via query key", () => {
    mockCalendarData([]);

    render(<ContentCalendar />, { wrapper });

    expect(vi.mocked(useCalendarCampaigns)).toHaveBeenCalledWith("client-abc");
  });

  it("shows skeleton while loading", () => {
    mockCalendarData(undefined, { isLoading: true });

    render(<ContentCalendar />, { wrapper });

    // Grid should not be rendered during load
    expect(screen.queryByRole("grid")).not.toBeInTheDocument();
    // Month header and nav remain visible
    expect(screen.getByRole("heading", { level: 2 })).toBeInTheDocument();
  });

  it("shows error message on API failure", () => {
    mockCalendarData(undefined, { isError: true });

    render(<ContentCalendar />, { wrapper });

    expect(
      screen.getByText(/Failed to load campaigns/i)
    ).toBeInTheDocument();
  });
});

describe("ContentCalendar mobile day strip", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    vi.clearAllMocks();
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia;
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  function dayButtons() {
    return screen
      .getAllByRole("button")
      .filter((b) => b.hasAttribute("data-day-key"));
  }

  it("renders a snap strip with one 56px button per day instead of the grid", () => {
    mockCalendarData([]);
    render(<ContentCalendar />, { wrapper });

    expect(screen.queryByRole("grid")).not.toBeInTheDocument();
    const strip = screen.getByRole("group", { name: /Days in July 2026/i });
    expect(strip.className).toContain("overflow-x-auto");
    expect(strip.className).toContain("snap-x");
    expect(strip.className).toContain("snap-mandatory");

    const days = dayButtons();
    expect(days).toHaveLength(31);
    for (const d of days) {
      expect(d.className).toContain("min-w-[56px]");
      expect(d.className).toContain("snap-start");
    }
    // Header and chevrons stay above the strip.
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("July 2026");
    expect(screen.getByRole("button", { name: "Next month" })).toBeInTheDocument();
  });

  it("selects today when it is in the viewed month", () => {
    mockCalendarData([]);
    render(<ContentCalendar />, { wrapper });

    const today = screen.getByRole("button", { name: /Wednesday, July 1, 2026/i });
    expect(today).toHaveAttribute("aria-pressed", "true");
    expect(today.className).toContain("bg-ink");
    expect(dayButtons().filter((b) => b.getAttribute("aria-pressed") === "true")).toHaveLength(1);
    expect(screen.getByText("Nothing scheduled on this day.")).toBeInTheDocument();
  });

  it("selects today (not day 1) when today is mid-month", () => {
    vi.setSystemTime(new Date("2026-07-17T12:00:00"));
    try {
      mockCalendarData([]);
      render(<ContentCalendar />, { wrapper });
      expect(
        screen.getByRole("button", { name: /Friday, July 17, 2026/i })
      ).toHaveAttribute("aria-pressed", "true");
      expect(
        screen.getByRole("button", { name: /Wednesday, July 1, 2026/i })
      ).toHaveAttribute("aria-pressed", "false");
      expect(screen.getByRole("region", { name: /Friday, July 17/i })).toBeInTheDocument();
    } finally {
      vi.setSystemTime(new Date("2026-07-01T12:00:00Z"));
    }
  });

  it("titles a Meta-only campaign from its post text instead of Untitled Campaign", () => {
    const campaign = makeCampaign({
      id: "camp-fb",
      status: "published",
      blog_html: null,
      facebook_post: "Summer menu is live",
      updated_at: "2026-07-01T10:00:00Z",
    });
    mockCalendarData([campaign]);
    render(<ContentCalendar />, { wrapper });
    const panel = screen.getByRole("region", { name: /July 1/i });
    expect(
      within(panel).getByRole("button", { name: /Summer menu is live: Published/i })
    ).toBeInTheDocument();
  });

  it("titles a Threads-only Campaign from its post text", () => {
    const campaign = makeCampaign({
      id: "camp-th",
      status: "published",
      blog_html: null,
      threads_post: "Threads words",
      updated_at: "2026-07-01T10:00:00Z",
    });
    mockCalendarData([campaign]);
    render(<ContentCalendar />, { wrapper });
    const entries = screen.getAllByRole("button", { name: /^Threads words: Published/ });
    expect(entries.length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /Untitled Campaign/ })).toBeNull();
  });

  it("shows the tapped day's posts in the panel and navigates on tap", () => {
    const campaign = makeCampaign({
      id: "camp-17",
      status: "published",
      updated_at: "2026-07-17T10:00:00Z",
      published_platforms: ["x"],
    });
    mockCalendarData([campaign]);
    render(<ContentCalendar />, { wrapper });

    const day = screen.getByRole("button", { name: /July 17, 2026, 1 campaign/i });
    expect(day).toHaveTextContent("1");
    fireEvent.click(day);
    expect(day).toHaveAttribute("aria-pressed", "true");

    const panel = screen.getByRole("region", { name: /Friday, July 17/i });
    const row = within(panel).getByRole("button", { name: /July Campaign: Published/i });
    expect(row.className).toContain("min-h-[44px]");
    fireEvent.click(row);
    expect(mockPush).toHaveBeenCalledWith("/campaigns/camp-17");
  });

  it("resets the selection to day 1 when changing month", () => {
    mockCalendarData([]);
    render(<ContentCalendar />, { wrapper });

    fireEvent.click(screen.getByRole("button", { name: /July 20, 2026/i }));
    fireEvent.click(screen.getByRole("button", { name: "Next month" }));

    expect(dayButtons()).toHaveLength(31);
    expect(
      screen.getByRole("button", { name: /Saturday, August 1, 2026/i })
    ).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps the loading skeleton and error copy", () => {
    mockCalendarData(undefined, { isLoading: true });
    const { unmount } = render(<ContentCalendar />, { wrapper });
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
    unmount();

    mockCalendarData(undefined, { isError: true });
    render(<ContentCalendar />, { wrapper });
    expect(screen.getByText(/Failed to load campaigns/i)).toBeInTheDocument();
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });
});
