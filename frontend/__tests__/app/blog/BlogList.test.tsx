import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("next/link", () => ({
  default: ({ href, children, className, ...rest }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className} {...rest}>
      {children}
    </a>
  ),
}));

const push = vi.fn();
const replace = vi.fn();
let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace, refresh: vi.fn() }),
  usePathname: () => "/articles",
  useSearchParams: () => search,
}));

const clientState: { activeClientId: string | null; isInitialized: boolean } = {
  activeClientId: "client-1",
  isInitialized: true,
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => clientState,
}));
const list = vi.fn();
vi.mock("@/lib/api", () => ({
  articlesApi: { list: (...args: unknown[]) => list(...args) },
}));

type Item = {
  id: string;
  slug: string;
  title: string;
  status: string;
  published_at: string;
  updated_at: string;
  scheduled_at?: string | null;
  origin?: string;
  campaign_id?: string | null;
  campaign_status?: CampaignStatus | null;
  featured_image_url: string | null;
  featured_image_alt: string | null;
  live_url: string | null;
};
const ARTICLES: Item[] = [
  {
    id: "a1",
    slug: "spring-launch",
    title: "Spring launch",
    status: "published",
    published_at: "2026-06-01T09:00:00",
    updated_at: "2026-06-02T09:00:00",
    featured_image_url: "https://cdn.example.com/spring.jpg",
    featured_image_alt: "Blossom on a branch",
    live_url: "https://blog.example.com/spring-launch",
  },
  {
    id: "a2",
    slug: "pricing-notes",
    title: "Pricing notes",
    status: "hidden",
    published_at: "2026-06-03T09:00:00",
    updated_at: "2026-06-04T09:00:00",
    featured_image_url: null,
    featured_image_alt: null,
    live_url: "https://blog.example.com/pricing-notes",
  },
];
let mockItems: Item[] = ARTICLES;
let mockTotal: number | null = null;
let mockLoading = false;
let mockError = false;
const refetch = vi.fn();
let lastQuery: { queryKey: unknown[]; queryFn: () => unknown } | null = null;
vi.mock("@tanstack/react-query", () => ({
  useQuery: (options: { queryKey: unknown[]; queryFn: () => unknown }) => {
    lastQuery = options;
    if (mockLoading) return { data: undefined, isLoading: true, isError: false, refetch };
    if (mockError) return { data: undefined, isLoading: false, isError: true, refetch };
    return {
      data: { items: mockItems, total: mockTotal ?? mockItems.length },
      isLoading: false,
      isError: false,
      refetch,
    };
  },
}));

import { BlogList } from "@/app/(app)/blog/blog-list";
import type { CampaignStatus } from "@/lib/types";
import { articleDateLine, articleListHref, articleLiveUrl, readArticleListParams } from "@/app/(app)/blog/articleList";

beforeEach(() => {
  push.mockReset();
  replace.mockReset();
  list.mockReset();
  refetch.mockReset();
  search = new URLSearchParams();
  mockItems = ARTICLES;
  mockTotal = null;
  mockLoading = false;
  mockError = false;
});

describe("BlogList status badges", () => {
  it("shows Published and Hidden with the kit badge", () => {
    const { container } = render(<BlogList />);
    const badges = Array.from(container.querySelectorAll<HTMLElement>("[data-family]"));
    expect(badges.map((b) => b.textContent)).toEqual(["Published", "Hidden"]);
    const [published, hidden] = badges;
    expect(published).toHaveAttribute("data-family", "done");
    expect(hidden).toHaveAttribute("data-family", "waiting");
    expect(hidden).not.toHaveClass("uppercase");
  });
});

describe("BlogList rows", () => {
  it("draws each article as a kit Card with one title link, a thumbnail and its date", () => {
    render(<BlogList />);
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    const [spring, pricing] = rows;

    const title = within(spring).getByRole("link", { name: "Spring launch" });
    expect(title).toHaveAttribute("href", "/articles/a1");
    expect(title).toHaveAttribute("data-card-link");
    expect(within(spring).getByRole("img", { name: "Blossom on a branch" })).toHaveAttribute(
      "src",
      "https://cdn.example.com/spring.jpg",
    );
    expect(spring.textContent).toMatch(/Published 1 Jun 2026/);

    // No featured image: a placeholder tile, named by the title beside it.
    const tile = pricing.querySelector("[data-media-thumb]");
    expect(tile).not.toBeNull();
    expect(within(pricing).queryByRole("img")).toBeNull();
    expect(pricing.textContent).toMatch(/Updated 4 Jun 2026/);
  });

  it("offers View live only for a published article, after the title in tab order", () => {
    render(<BlogList />);
    const [spring, pricing] = screen.getAllByRole("listitem");
    const live = within(spring).getByRole("link", { name: "View live: Spring launch, opens in a new tab" });
    expect(live).toHaveAttribute("href", "https://blog.example.com/spring-launch");
    expect(live).toHaveAttribute("target", "_blank");
    expect(live).toHaveAttribute("rel", "noopener noreferrer");
    expect(live).toHaveClass("relative", "z-10");
    const links = within(spring).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(["Spring launch", "View live"]);
    // Hidden: the server still sends the permalink, but there is no link.
    expect(within(pricing).queryByRole("link", { name: /View live/ })).toBeNull();
  });
});

describe("articleLiveUrl and articleDateLine", () => {
  it("keeps only http and https links of published articles", () => {
    expect(articleLiveUrl({ status: "published", live_url: "https://a.example/x" })).toBe("https://a.example/x");
    expect(articleLiveUrl({ status: "published", live_url: "http://a.example/x" })).toBe("http://a.example/x");
    expect(articleLiveUrl({ status: "published", live_url: "javascript:alert(1)" })).toBeUndefined();
    expect(articleLiveUrl({ status: "published", live_url: "data:text/html,x" })).toBeUndefined();
    expect(articleLiveUrl({ status: "published", live_url: null })).toBeUndefined();
    expect(articleLiveUrl({ status: "hidden", live_url: "https://a.example/x" })).toBeUndefined();
  });

  it("reads naive server dates as UTC and skips bad ones", () => {
    const line = articleDateLine({ status: "published", published_at: "2026-06-01T09:00:00", updated_at: "" });
    expect(line?.label).toBe("Published");
    expect(line?.iso).toBe("2026-06-01T09:00:00.000Z");
    expect(articleDateLine({ status: "hidden", published_at: "", updated_at: "not a date" })).toBeNull();
  });

  it("reads and writes the address", () => {
    expect(readArticleListParams(new URLSearchParams("q=%20spring%20&page=3"))).toEqual({ q: "spring", page: 3 });
    expect(readArticleListParams(new URLSearchParams("page=-2"))).toEqual({ q: "", page: 1 });
    expect(readArticleListParams(new URLSearchParams("page=abc"))).toEqual({ q: "", page: 1 });
    const params = new URLSearchParams("q=spring&page=2&x=1");
    expect(articleListHref("/articles", params, { q: "", page: 1 })).toBe("/articles?x=1");
    expect(articleListHref("/articles", params, { page: 3 })).toBe("/articles?q=spring&page=3&x=1");
    expect(articleListHref("/articles", new URLSearchParams(), { q: "  autumn " })).toBe("/articles?q=autumn");
  });
});

describe("BlogList search", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("puts the title search in the address after 300 ms and goes back to page 1", () => {
    vi.useFakeTimers();
    search = new URLSearchParams("page=2");
    mockTotal = 45;
    render(<BlogList />);
    const field = screen.getByRole("searchbox", { name: "Search articles" });
    fireEvent.change(field, { target: { value: "spri" } });
    act(() => vi.advanceTimersByTime(200));
    fireEvent.change(field, { target: { value: "spring " } });
    act(() => vi.advanceTimersByTime(299));
    expect(replace).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(replace).toHaveBeenCalledTimes(1);
    expect(replace).toHaveBeenCalledWith("/articles?q=spring", { scroll: false });
  });

  it("is 44px high on a phone", () => {
    render(<BlogList />);
    expect(screen.getByRole("searchbox")).toHaveClass("max-md:min-h-11");
  });

  it("limits the search to 200 characters, as the server does", () => {
    render(<BlogList />);
    expect(screen.getByRole("searchbox", { name: "Search articles" })).toHaveAttribute("maxLength", "200");
  });

  it("keeps typing that comes after a sent search, and follows Back", () => {
    vi.useFakeTimers();
    const { rerender } = render(<BlogList />);
    const field = screen.getByRole("searchbox", { name: "Search articles" });
    fireEvent.change(field, { target: { value: "spri" } });
    act(() => vi.advanceTimersByTime(300));
    expect(replace).toHaveBeenLastCalledWith("/articles?q=spri", { scroll: false });
    fireEvent.change(field, { target: { value: "spring" } });
    // The sent search lands in the address while the user is still typing.
    search = new URLSearchParams("q=spri");
    rerender(<BlogList />);
    expect(field).toHaveValue("spring");
    // Back to the plain list: the field follows the address.
    search = new URLSearchParams();
    rerender(<BlogList />);
    expect(field).toHaveValue("");
  });

  it("asks the server for the search and the page, 20 at a time", async () => {
    search = new URLSearchParams("q=spring&page=2");
    mockTotal = 45;
    render(<BlogList />);
    expect(screen.getByRole("searchbox", { name: "Search articles" })).toHaveValue("spring");
    expect(lastQuery?.queryKey).toEqual(["articles", "client-1", { q: "spring", page: 2 }]);
    list.mockResolvedValue({ items: [], total: 0 });
    await lastQuery!.queryFn();
    expect(list).toHaveBeenCalledWith("client-1", undefined, 2, 20, "spring");
  });

  it("says when nothing matches and clears the search", () => {
    search = new URLSearchParams("q=zzz");
    mockItems = [];
    render(<BlogList />);
    expect(screen.getByText("No articles match this search.")).toBeInTheDocument();
    // Not the first-run empty state: that one is for a Client with no articles.
    expect(screen.queryByText("No articles yet.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(push).toHaveBeenCalledWith("/articles");
    expect(screen.getByRole("searchbox", { name: "Search articles" })).toHaveValue("");
  });
});

describe("BlogList pagination", () => {
  it("shows Previous, Page 1 of 3 and Next with the kit Button", () => {
    mockTotal = 45;
    render(<BlogList />);
    const nav = screen.getByRole("navigation", { name: "Pages" });
    expect(within(nav).getByText("Page 1 of 3")).toBeInTheDocument();
    const previous = within(nav).getByRole("button", { name: "Previous" });
    expect(previous).toBeDisabled();
    fireEvent.click(within(nav).getByRole("button", { name: "Next" }));
    expect(push).toHaveBeenCalledWith("/articles?page=2");
  });

  it("keeps the search when paging and drops page=1 from the address", () => {
    search = new URLSearchParams("q=spring&page=2");
    mockTotal = 45;
    render(<BlogList />);
    const nav = screen.getByRole("navigation", { name: "Pages" });
    expect(within(nav).getByText("Page 2 of 3")).toBeInTheDocument();
    fireEvent.click(within(nav).getByRole("button", { name: "Previous" }));
    expect(push).toHaveBeenCalledWith("/articles?q=spring");
  });

  it("has no page controls for a single page", () => {
    render(<BlogList />);
    expect(screen.queryByRole("navigation", { name: "Pages" })).toBeNull();
  });
});

describe("BlogList loading and error", () => {
  it("shows skeleton rows with thumbnails while loading", () => {
    mockLoading = true;
    const { container } = render(<BlogList />);
    expect(screen.getByText("Loading Blog")).toBeInTheDocument();
    const rows = container.querySelectorAll("[data-skeleton='row']");
    expect(rows).toHaveLength(3);
    expect(rows[0].querySelector(".size-12")).not.toBeNull();
  });

  it("shows the kit alert with Try again on error", () => {
    mockError = true;
    render(<BlogList />);
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toMatch(/could not be loaded/);
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });
});

describe("BlogList scheduled articles", () => {
  // Local clock parts, so the text is the same in every time zone.
  const at = new Date(2099, 0, 5, 9, 0).toISOString();

  it("shows the Scheduled badge and when the article goes out", () => {
    mockItems = [{ ...ARTICLES[1], scheduled_at: at }];
    const { container } = render(<BlogList />);
    expect(container.querySelector("[data-family]")).toHaveTextContent(/^Scheduled$/);
    const time = screen.getByText("Mon 5 Jan 2099, 9:00 AM");
    expect(time.tagName).toBe("TIME");
    expect(time.parentElement).toHaveTextContent("Goes out Mon 5 Jan 2099, 9:00 AM");
  });

  it.each([
    ["pending_approval", "Its Campaign needs review"],
    ["rejected", "Its Campaign was rejected"],
  ] as const)("does not say it goes out while its Campaign is %s", (campaign_status, note) => {
    mockItems = [{ ...ARTICLES[1], scheduled_at: at, origin: "campaign", campaign_id: "c1", campaign_status }];
    render(<BlogList />);
    expect(screen.queryByText(/Goes out/)).toBeNull();
    expect(screen.getByText("Mon 5 Jan 2099, 9:00 AM").parentElement).toHaveTextContent(/^Scheduled for Mon 5 Jan/);
    expect(screen.getByText(note, { exact: false })).toBeInTheDocument();
  });

  it("says Was due once the time has passed", () => {
    const line = articleDateLine({ ...ARTICLES[1], status: "hidden", scheduled_at: at }, new Date(2099, 0, 5, 9, 1));
    expect(line).toMatchObject({ label: "Was due", text: "Mon 5 Jan 2099, 9:00 AM" });
  });
});

describe("BlogList header action", () => {
  it("offers a primary New article that asks how to write it", () => {
    render(<BlogList />);
    const header = screen.getByRole("heading", { level: 1 }).closest("header")!;
    const link = within(header).getByRole("link", { name: "New article" });
    expect(link).toHaveAttribute("href", "/articles/new");
    expect(link).toHaveClass("bg-ink");
    expect(link.querySelector("svg.lucide-plus")).not.toBeNull();
  });
});

describe("BlogList header action while loading", () => {
  it("is hidden until the list has loaded with articles", () => {
    mockLoading = true;
    try {
      const { rerender } = render(<BlogList />);
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
      mockLoading = false;
      clientState.isInitialized = false;
      rerender(<BlogList />);
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
      clientState.isInitialized = true;
      rerender(<BlogList />);
      expect(screen.getByRole("link", { name: "New article" })).toBeInTheDocument();
    } finally {
      mockLoading = false;
      clientState.isInitialized = true;
    }
  });
});

describe("BlogList empty state", () => {
  it("shows the kit empty state with New article in a dashed box", () => {
    mockItems = [];
    render(<BlogList />);
    const heading = screen.getByRole("heading", { level: 2, name: "No articles yet." });
    const box = heading.closest("[data-empty-state]");
    expect(box).toHaveAttribute("data-empty-state", "page");
    expect(box).toHaveClass("border-dashed");
    expect(screen.getByText("Write one yourself, or have one written from your notes.")).toBeInTheDocument();
    const newArticle = screen.getAllByRole("link", { name: "New article" });
    expect(newArticle).toHaveLength(1);
    expect(box).toContainElement(newArticle[0]);
    expect(newArticle[0]).toHaveAttribute("href", "/articles/new");
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
});

describe("BlogList with no client", () => {
  it("asks for a client instead of showing an empty list", () => {
    clientState.activeClientId = null;
    try {
      render(<BlogList />);
      expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
      expect(screen.getByText("Choose a client in the sidebar or create one.")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
      expect(screen.queryByRole("searchbox")).toBeNull();
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
    } finally {
      clientState.activeClientId = "client-1";
    }
  });
});
