import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, within } from "@testing-library/react";
import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from "react";
import type { SubscriptionInfo } from "@/lib/types";

const mockNavigate = vi.fn();
let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));
// A Link that records where it goes instead of routing.
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    onClick,
    ...rest
  }: { href: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a
      href={href}
      {...rest}
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        onClick?.(e);
        e.preventDefault();
        mockNavigate(href);
      }}
    >
      {children}
    </a>
  ),
}));

let mockSubscription: { data: SubscriptionInfo | undefined } = { data: undefined };
vi.mock("@/hooks/useSubscription", () => ({
  useSubscription: () => mockSubscription,
}));

import { CreateDialog } from "@/components/create/CreateDialog";
import { CreateChoices, formatResetDate } from "@/components/create/CreateChoices";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import type { ClientListItem } from "@/lib/types";

const BANNED = /[—]|--|!|[\u{1F300}-\u{1FAFF}]/u;

function subscription(over: Partial<SubscriptionInfo> = {}): SubscriptionInfo {
  return {
    plan_tier: "starter",
    status: "active",
    campaigns_used: 7,
    clients_count: 1,
    image_gen_used: 0,
    roadmaps_used: 0,
    billing_cycle_start: "2026-12-01T00:00:00Z",
    billing_cycle_end: "2099-01-01T00:00:00Z",
    plan_limits: { clients: 2, campaigns: 10, image_gens: 10, roadmaps: 1 },
    ...over,
  };
}

function setClient(active: boolean, over: Partial<ReturnType<typeof useClientStore.getState>> = {}) {
  useClientStore.setState({
    clients: active ? ([{ id: "c1", name: "Acme" }] as ClientListItem[]) : [],
    activeClientId: active ? "c1" : null,
    isInitialized: true,
    loadFailed: false,
    ...over,
  });
}

function Opener() {
  const open = useUIStore((s) => s.openCreateDialog);
  return (
    <button type="button" onClick={open}>
      Create
    </button>
  );
}

function openDialog() {
  return openDialogWith().dialog;
}

function openDialogWith() {
  const view = render(
    <>
      <Opener />
      <CreateDialog />
    </>
  );
  const opener = screen.getByRole("button", { name: "Create" });
  // fireEvent.click does not move focus as a real click does.
  act(() => opener.focus());
  fireEvent.click(opener);
  return { view, dialog: screen.getByRole("dialog", { name: "Create" }) };
}

function describedText(el: HTMLElement): string {
  return (el.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
}

beforeEach(() => {
  mockNavigate.mockReset();
  mockPathname = "/dashboard";
  mockSubscription = { data: subscription() };
  setClient(true);
  useUIStore.setState({ isCreateDialogOpen: false });
});

afterEach(() => {
  document.body.style.overflow = "";
});

describe("CreateDialog", () => {
  it("lists five card links with descriptions, the client line and the usage line", () => {
    const dialog = openDialog();
    expect(within(dialog).getByText("For Acme")).toBeInTheDocument();
    expect(dialog).toHaveAccessibleDescription("For Acme");

    const links = within(dialog).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual([
      "Write from my notes",
      "Write an article",
      "Post my media",
      "Make clips from a recording",
      "Plan my week",
    ]);
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/campaigns/new",
      "/articles/new",
      "/campaigns/new/media",
      "/clients/c1/clips?open=1",
      "/roadmap/new",
    ]);
    expect(describedText(links[0])).toBe(
      "Paste notes or talk them through. PersonPress writes the article and posts in Acme's voice."
    );
    expect(describedText(links[1])).toBe("Write it yourself in Blog, then publish it now or schedule it.");
    expect(describedText(links[2])).toBe("Start from a video or images. Pick where it goes, then review the text.");
    expect(describedText(links[3])).toBe("Open a long video, find the best moments and post them as clips.");
    expect(describedText(links[4])).toBe(
      "A week of posts from one brief, scheduled across your platforms. 0 of 1 week plans used this month."
    );
    for (const link of links) expect(link).not.toHaveAttribute("aria-disabled");
    expect(within(dialog).getByText("7 of 10 Campaigns used this month.")).toBeInTheDocument();
    expect(within(dialog).getByText("0 of 1 week plans used this month.")).toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(BANNED);
  });

  it("closes and navigates when a card is chosen, leaving focus to the next page", () => {
    const dialog = openDialog();
    fireEvent.click(within(dialog).getByRole("link", { name: "Make clips from a recording" }));
    expect(mockNavigate).toHaveBeenCalledWith("/clients/c1/clips?open=1");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(useUIStore.getState().isCreateDialogOpen).toBe(false);
    // Not back on Create: the Clips page focuses its open-recording control.
    expect(document.activeElement).not.toBe(screen.getByRole("button", { name: "Create" }));
  });

  it("returns focus to the opener again on the next Esc close after a card was chosen", () => {
    const dialog = openDialog();
    fireEvent.click(within(dialog).getByRole("link", { name: "Plan my week" }));
    const opener = screen.getByRole("button", { name: "Create" });
    act(() => opener.focus());
    fireEvent.click(opener);
    expect(screen.getByRole("dialog", { name: "Create" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(opener);
  });

  it("closes when the page changes", () => {
    const { view } = openDialogWith();
    mockPathname = "/campaigns";
    view.rerender(
      <>
        <Opener />
        <CreateDialog />
      </>
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(useUIStore.getState().isCreateDialogOpen).toBe(false);
  });

  it("encodes the Client id in the Clips link", () => {
    setClient(true, { clients: [{ id: "a b/c", name: "Acme" }] as ClientListItem[], activeClientId: "a b/c" });
    const dialog = openDialog();
    expect(within(dialog).getByRole("link", { name: "Make clips from a recording" })).toHaveAttribute(
      "href",
      "/clients/a%20b%2Fc/clips?open=1"
    );
  });

  it("returns focus to the opener when closed with Esc", () => {
    openDialog();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Create" }));
  });

  it("disables every card with See plans when the trial has ended", () => {
    mockSubscription = { data: subscription({ status: "trial_expired" }) };
    const dialog = openDialog();
    const alert = within(dialog).getByText(
      "Your trial has ended. To keep creating and publishing, choose a plan."
    );
    expect(alert).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");

    const cards = within(dialog).getAllByRole("link").filter((l) => l.textContent !== "See plans");
    expect(cards).toHaveLength(5);
    for (const card of cards) {
      expect(card).toHaveAttribute("aria-disabled", "true");
      expect(card).not.toHaveAttribute("href");
      expect(card.tabIndex).toBe(0);
      expect(describedText(card)).toContain("Your trial has ended.");
      fireEvent.click(card);
    }
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(within(dialog).queryByText(/used this month/)).toBeNull();
  });

  it.each([
    ["canceled", "Your plan is canceled. To keep creating and publishing, choose a plan.", "See plans", "/account#choose-plan"],
    [
      "past_due",
      "Your last payment did not go through. Update your payment details to keep creating and publishing.",
      "Update payment",
      "/account#billing",
    ],
    [
      "unpaid",
      "Your last payment did not go through. Update your payment details to keep creating and publishing.",
      "Update payment",
      "/account#billing",
    ],
  ])("disables every card when the subscription is %s", (status, message, label, href) => {
    mockSubscription = { data: subscription({ status }) };
    const dialog = openDialog();
    expect(within(dialog).getByText(message)).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: label })).toHaveAttribute("href", href);
    expect(within(dialog).getByRole("link", { name: "Write from my notes" })).toHaveAttribute("aria-disabled", "true");
    expect(within(dialog).getByRole("link", { name: "Plan my week" })).toHaveAttribute("aria-disabled", "true");
  });

  it("closes when See plans is followed", () => {
    mockSubscription = { data: subscription({ status: "trial_expired" }) };
    const dialog = openDialog();
    fireEvent.click(within(dialog).getByRole("link", { name: "See plans" }));
    expect(mockNavigate).toHaveBeenCalledWith("/account#choose-plan");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("disables the notes and media cards at the Campaign limit, with the reset date", () => {
    mockSubscription = { data: subscription({ campaigns_used: 10 }) };
    const dialog = openDialog();
    const notes = within(dialog).getByRole("link", { name: "Write from my notes" });
    expect(notes).toHaveAttribute("aria-disabled", "true");
    expect(describedText(notes)).toContain("You have used 10 of 10 Campaigns this month. Resets on 1 Jan.");
    const media = within(dialog).getByRole("link", { name: "Post my media" });
    expect(media).toHaveAttribute("aria-disabled", "true");
    expect(describedText(media)).toContain("You have used 10 of 10 Campaigns this month. Resets on 1 Jan.");
    expect(within(dialog).getByRole("link", { name: "Make clips from a recording" })).not.toHaveAttribute(
      "aria-disabled"
    );
    expect(within(dialog).getByRole("link", { name: "Plan my week" })).not.toHaveAttribute("aria-disabled");
    fireEvent.click(notes);
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it.each([
    ["missing", ""],
    ["in the past", "2020-01-01T00:00:00Z"],
  ])("leaves out the reset date when the cycle end is %s", (_, end) => {
    mockSubscription = { data: subscription({ campaigns_used: 10, billing_cycle_end: end }) };
    const dialog = openDialog();
    expect(within(dialog).getAllByText("You have used 10 of 10 Campaigns this month.")).toHaveLength(2);
    expect(within(dialog).queryByText(/Resets on/)).toBeNull();
  });

  it("formats only a future reset date", () => {
    const now = Date.parse("2026-12-03T00:00:00Z");
    expect(formatResetDate("2027-01-01T00:00:00Z", now)).toBe("1 Jan");
    expect(formatResetDate("2026-12-01T00:00:00Z", now)).toBeNull();
    expect(formatResetDate(undefined, now)).toBeNull();
    expect(formatResetDate("not a date", now)).toBeNull();
  });

  it("disables Plan my week when the week plans are used", () => {
    mockSubscription = { data: subscription({ roadmaps_used: 1 }) };
    const dialog = openDialog();
    const plan = within(dialog).getByRole("link", { name: "Plan my week" });
    expect(plan).toHaveAttribute("aria-disabled", "true");
    expect(describedText(plan)).toContain("You have used all week plans for this month.");
    expect(within(dialog).getByRole("link", { name: "Write from my notes" })).not.toHaveAttribute("aria-disabled");
  });

  it("shows no usage line on an unlimited plan", () => {
    mockSubscription = {
      data: subscription({
        plan_tier: "agency",
        plan_limits: { clients: 20, campaigns: 999_999, image_gens: 100, roadmaps: 999_999 },
      }),
    };
    const dialog = openDialog();
    expect(within(dialog).queryByText(/used this month/)).toBeNull();
  });

  it("shows the week plans usage under Plan my week on a limited plan", () => {
    mockSubscription = {
      data: subscription({ plan_limits: { clients: 2, campaigns: 10, image_gens: 10, roadmaps: 4 }, roadmaps_used: 1 }),
    };
    const dialog = openDialog();
    const plan = within(dialog).getByRole("link", { name: "Plan my week" });
    expect(plan).not.toHaveAttribute("aria-disabled");
    expect(describedText(plan)).toContain("1 of 4 week plans used this month.");
  });

  it("enables every card and shows no line while the subscription is unknown", () => {
    mockSubscription = { data: undefined };
    const dialog = openDialog();
    for (const link of within(dialog).getAllByRole("link")) expect(link).not.toHaveAttribute("aria-disabled");
    expect(within(dialog).queryByText(/used this month/)).toBeNull();
  });

  it("waits for the Clients to load instead of asking for one", () => {
    setClient(false, { isInitialized: false });
    const dialog = openDialog();
    expect(within(dialog).queryByText(/Create a Client first/)).toBeNull();
    expect(within(dialog).queryAllByRole("link")).toHaveLength(0);
    expect(within(dialog).getByText("Loading Create choices")).toBeInTheDocument();
  });

  it("says the Clients could not be loaded, not that there are none", () => {
    setClient(false, { loadFailed: true });
    const dialog = openDialog();
    expect(within(dialog).queryByText(/Create a Client first/)).toBeNull();
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Your Clients could not be loaded. Refresh the page to try again."
    );
  });

  it("shows the cards when the load failed but a Client is active", () => {
    setClient(true, { loadFailed: true });
    const dialog = openDialog();
    expect(within(dialog).getByRole("link", { name: "Write from my notes" })).toBeInTheDocument();
  });

  it("asks for a Client first when there is none", () => {
    setClient(false);
    const dialog = openDialog();
    expect(within(dialog).getByText("Create a Client first. Everything you make belongs to one.")).toBeInTheDocument();
    const links = within(dialog).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveTextContent("New client");
    expect(links[0]).toHaveAttribute("href", "/clients/new");
    expect(within(dialog).queryByText(/^For /)).toBeNull();
  });
});

describe("CreateChoices inline", () => {
  it("renders the five choices without a dialog", () => {
    render(<CreateChoices />);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getAllByRole("link")).toHaveLength(5);
    expect(screen.getAllByRole("listitem")).toHaveLength(5);
  });

  it("a disabled card does nothing on Enter", () => {
    mockSubscription = { data: subscription({ roadmaps_used: 1 }) };
    render(<CreateChoices />);
    const plan = screen.getByRole("link", { name: "Plan my week" });
    act(() => plan.focus());
    expect(document.activeElement).toBe(plan);
    fireEvent.keyDown(plan, { key: "Enter" });
    expect(mockNavigate).not.toHaveBeenCalled();
  });
});
