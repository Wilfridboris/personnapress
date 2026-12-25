import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { StrictMode } from "react";
import { render, screen, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/ClientSwitcher", () => ({ ClientSwitcher: () => null }));
vi.mock("@/components/layout/sidebar", () => ({ Sidebar: () => null }));
vi.mock("@/components/layout/TrialNudgeToast", () => ({ TrialNudgeToast: () => null }));
vi.mock("@/components/common/UpgradePromptModal", () => ({ UpgradePromptModal: () => null }));
vi.mock("@/lib/api", () => ({
  clientsApi: {
    list: vi.fn().mockResolvedValue({ clients: [], plan_at_limit: false, plan_tier: "free", client_limit: 1 }),
  },
  subscriptionsApi: {
    getStatus: vi.fn().mockResolvedValue({ status: "active" }),
    getMe: vi.fn().mockResolvedValue({ status: "active" }),
  },
}));

import { PageHeader } from "@/components/ui/PageHeader";
import * as kit from "@/components/ui";
import { AppShell } from "@/components/layout/AppShell";
import {
  NAVIGATION_FOCUS_TTL_MS,
  markClientNavigation,
  resetNavigationFocus,
} from "@/lib/navigation-focus";
import { isModalOpen } from "@/components/ui/Dialog";

/** What AppShell does on a pathname change: the address bar moves, then the mark. */
function navigate(pathname: string) {
  window.history.pushState({}, "", pathname);
  markClientNavigation(pathname);
}

beforeEach(() => {
  resetNavigationFocus();
  mockPathname = "/dashboard";
  window.history.pushState({}, "", "/dashboard");
  (document.activeElement as HTMLElement | null)?.blur?.();
});

describe("PageHeader (Kit 4.5)", () => {
  it("is exported from the kit", () => {
    expect(kit.PageHeader).toBe(PageHeader);
  });

  it("renders one programmatically focusable H1 in the display face", () => {
    render(<PageHeader title="Content Calendar" />);
    const headings = screen.getAllByRole("heading", { level: 1 });
    expect(headings).toHaveLength(1);
    const h1 = headings[0];
    expect(h1).toHaveTextContent("Content Calendar");
    expect(h1).toHaveAttribute("tabindex", "-1");
    expect(h1.className).toContain("font-display");
    // Wraps, never truncates.
    expect(h1.className).not.toMatch(/\btruncate\b|line-clamp/);
    // An app may call itself 80 letters without a space. break-words beats anywhere and leaves the H1 as wide as the word.
    expect(h1).toHaveClass("min-w-0", "[overflow-wrap:anywhere]");
    expect(h1).not.toHaveClass("break-words");
  });

  it("renders the back link on its own line above the title, with an aria-hidden arrow", () => {
    render(<PageHeader title="Write from my notes" back={{ href: "/campaigns", label: "Back to Content" }} />);
    const link = screen.getByRole("link", { name: "Back to Content" });
    expect(link).toHaveAttribute("href", "/campaigns");
    expect(link.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    const h1 = screen.getByRole("heading", { level: 1 });
    expect(link.compareDocumentPosition(h1) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(h1.contains(link)).toBe(false);
  });

  it("renders subtitle, status, actions and meta", () => {
    render(
      <PageHeader
        title="Dashboard"
        titleId="dash-title"
        subtitle="Your content pipeline at a glance."
        status={<span>Needs review</span>}
        actions={<button type="button">New Campaign</button>}
        meta={<span>Saved</span>}
      />
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveAttribute("id", "dash-title");
    expect(screen.getByText("Your content pipeline at a glance.")).toBeInTheDocument();
    expect(screen.getByText("Needs review")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New Campaign" })).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
  });

  it("leaves out the optional parts when not given", () => {
    const { container } = render(<PageHeader title="Account" />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(container.querySelectorAll("p")).toHaveLength(0);
  });

  it("does not move focus on a first page load", () => {
    render(<PageHeader title="Content Calendar" />);
    expect(document.activeElement).toBe(document.body);
  });

  it("focuses the H1 when a client navigation is marked after it mounts", () => {
    render(<PageHeader title="Content Calendar" />);
    act(() => navigate("/calendar"));
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });

  it("focuses the H1 when it mounts after the navigation was marked (page that loads first)", () => {
    navigate("/roadmap/1/review");
    render(<PageHeader title="Review your week" />);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });

  it("hands the mark on when the focused H1 is replaced by another header on the same page", () => {
    navigate("/clients/c1/clips/r1");
    const view = render(<PageHeader key="loading" title="Recording" />);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "Recording" }));
    view.rerender(<PageHeader key="loaded" title="clip.mp4" />);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "clip.mp4" }));
  });

  it("takes each navigation once: a header mounting after the user moved on does not steal focus", () => {
    navigate("/clients/c1/clips/r1");
    const view = render(
      <>
        <PageHeader key="a" title="Recording" />
        <button type="button">Open a recording</button>
      </>
    );
    const button = screen.getByRole("button", { name: "Open a recording" });
    button.focus();
    view.rerender(
      <>
        <PageHeader key="b" title="clip.mp4" />
        <button type="button">Open a recording</button>
      </>
    );
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Open a recording" }));
  });

  it("ignores a mark set for another pathname", () => {
    markClientNavigation("/campaigns/abc");
    window.history.pushState({}, "", "/calendar");
    render(<PageHeader title="Content Calendar" />);
    expect(document.activeElement).toBe(document.body);
  });

  it("lets a mark expire on a page with no PageHeader, so a later header does not steal focus", () => {
    vi.useFakeTimers();
    try {
      navigate("/campaigns/abc");
      vi.advanceTimersByTime(NAVIGATION_FOCUS_TTL_MS);
      render(<PageHeader title="Late heading" />);
      expect(document.activeElement).toBe(document.body);
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves focus in an open dialog and keeps the mark for after it closes", () => {
    const view = render(
      <>
        <PageHeader key="a" title="Content Calendar" />
        <div role="dialog" aria-modal="true">
          <button type="button">Inside</button>
        </div>
      </>
    );
    const inside = screen.getByRole("button", { name: "Inside" });
    inside.focus();
    act(() => navigate("/calendar"));
    expect(document.activeElement).toBe(inside);

    view.rerender(<PageHeader key="b" title="Content Calendar" />);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });

  it("ignores a closed drawer that stays in the DOM, hidden and inert", () => {
    render(
      <>
        <PageHeader title="Content Calendar" />
        <div role="dialog" aria-modal="true" aria-hidden="true" inert />
      </>
    );
    act(() => navigate("/calendar"));
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });
});

describe("isModalOpen", () => {
  function mount(html: string) {
    const host = document.createElement("div");
    host.innerHTML = html;
    document.body.appendChild(host);
    return host;
  }

  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("counts a visible aria-modal dialog", () => {
    mount('<div role="dialog" aria-modal="true"></div>');
    expect(isModalOpen()).toBe(true);
  });

  it.each([
    ['<div aria-hidden="true"><div role="dialog" aria-modal="true"></div></div>', "an aria-hidden ancestor"],
    ['<div inert><div role="dialog" aria-modal="true"></div></div>', "an inert ancestor"],
    ['<div hidden><div role="dialog" aria-modal="true"></div></div>', "a hidden ancestor"],
    ['<div role="dialog" aria-modal="true" hidden></div>', "its own hidden attribute"],
  ])("ignores a dialog hidden by %s", (html) => {
    mount(html);
    expect(isModalOpen()).toBe(false);
  });

  it("counts a native dialog opened as modal, not one opened with show()", () => {
    const host = mount("<dialog open></dialog>");
    const dialog = host.querySelector("dialog") as HTMLDialogElement;
    expect(isModalOpen()).toBe(false);
    // jsdom has no showModal(): stand in for the :modal state.
    const matches = dialog.matches.bind(dialog);
    vi.spyOn(dialog, "matches").mockImplementation((selector: string) =>
      selector === ":modal" ? true : matches(selector)
    );
    expect(isModalOpen()).toBe(true);
  });
});

describe("AppShell and PageHeader: focus after client navigation", () => {
  function shell(page: React.ReactNode, qc: QueryClient) {
    return (
      <QueryClientProvider client={qc}>
        <AppShell>{page}</AppShell>
      </QueryClientProvider>
    );
  }

  it("does not move focus on the first load, also under Strict Mode", () => {
    const qc = new QueryClient();
    render(<StrictMode>{shell(<PageHeader title="Dashboard" />, qc)}</StrictMode>);
    expect(document.activeElement).toBe(document.body);
  });

  it("moves focus to the new page's H1 after a pathname change", () => {
    const qc = new QueryClient();
    const view = render(shell(<PageHeader key="/dashboard" title="Dashboard" />, qc));
    expect(document.activeElement).toBe(document.body);

    mockPathname = "/calendar";
    window.history.pushState({}, "", "/calendar");
    view.rerender(shell(<PageHeader key="/calendar" title="Content Calendar" />, qc));
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "Content Calendar" }));
  });

  it("does not move focus when the route re-renders without a pathname change", () => {
    const qc = new QueryClient();
    const view = render(shell(<PageHeader title="Dashboard" />, qc));
    view.rerender(shell(<PageHeader title="Dashboard" subtitle="Updated" />, qc));
    expect(document.activeElement).toBe(document.body);
  });
});
