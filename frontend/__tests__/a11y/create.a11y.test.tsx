import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ClientListItem, SubscriptionInfo } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for Create: the Create dialog in its
// states, and the new Campaign (notes) page.

const mockSearch = vi.hoisted(() => ({ value: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mockSearch.value),
  usePathname: () => "/dashboard",
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

let mockSubscription: { data: SubscriptionInfo | undefined } = { data: undefined };
vi.mock("@/hooks/useSubscription", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useSubscription")>()),
  useSubscription: () => mockSubscription,
}));

const mockCreate = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({
  campaignsApi: { create: mockCreate },
  publishingApi: {
    listConnections: vi.fn().mockResolvedValue({
      items: [
        { platform: "x", connected: true, account_identifier: "@acme" },
        { platform: "linkedin", connected: true, account_identifier: "Acme" },
      ],
    }),
  },
  subscriptionsApi: { getMe: vi.fn().mockResolvedValue({}) },
  APIError: class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code = "UNKNOWN", status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  },
}));

import { CreateDialog } from "@/components/create/CreateDialog";
import NewCampaignPage from "@/app/(app)/campaigns/new/page";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import { APIError } from "@/lib/api";
import { AppMain } from "@/components/layout/AppShell";
import { resetStickyFootersForTest } from "@/hooks/useStickyFooter";

const TRIAL_ENDED = "Your trial has ended. To keep creating and publishing, choose a plan.";
const LIMIT_REACHED = /^You have used 10 of 10 Campaigns this month\./;
const NO_CLIENT = "Create a Client first. Everything you make belongs to one.";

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

function setClient(active: boolean) {
  useClientStore.setState({
    clients: active ? ([{ id: "c1", name: "Acme", brand_voice_profile: null, brand_voice_profile_status: null }] as unknown as ClientListItem[]) : [],
    activeClientId: active ? "c1" : null,
    isInitialized: true,
    loadFailed: false,
  });
}

function openCreate() {
  // As in AppShell: the dialog sits next to the app's <main>, opened from the shell.
  render(
    <>
      <button type="button" onClick={() => useUIStore.getState().openCreateDialog()}>
        Create
      </button>
      <CreateDialog />
      <AppMain>
        <h1>Dashboard</h1>
      </AppMain>
    </>,
  );
  const opener = screen.getByRole("button", { name: "Create" });
  act(() => opener.focus());
  fireEvent.click(opener);
  return screen.getByRole("dialog", { name: "Create" });
}

function renderNewCampaign() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppMain>
        <NewCampaignPage />
      </AppMain>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockSearch.value = "";
  mockSubscription = { data: subscription() };
  setClient(true);
  useUIStore.setState({ isCreateDialogOpen: false });
  mockCreate.mockReset();
});

afterEach(() => {
  document.body.style.overflow = "";
  resetStickyFootersForTest();
});

describe("Create dialog a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("open with the four choices and the usage line", async () => {
    const dialog = openCreate();
    const cards = within(dialog).getAllByRole("link");
    expect(cards).toHaveLength(4);
    for (const card of cards) expect(card).not.toHaveAttribute("aria-disabled");
    expect(within(dialog).getByText("7 of 10 Campaigns used this month.")).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
  });

  it("trial ended: every choice disabled with the reason", async () => {
    mockSubscription = { data: subscription({ status: "trial_expired" }) };
    const dialog = openCreate();
    expect(within(dialog).getByText(TRIAL_ENDED)).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
  });

  it("Campaign limit reached", async () => {
    mockSubscription = { data: subscription({ campaigns_used: 10 }) };
    const dialog = openCreate();
    // Shown on the card it blocks, and as its description.
    expect(within(dialog).getAllByText(LIMIT_REACHED).length).toBeGreaterThan(0);
    expect(within(dialog).getByRole("link", { name: "Write from my notes" })).toHaveAttribute("aria-disabled", "true");
    await expectNoSeriousViolations(document.body);
  });

  it("no Client yet", async () => {
    setClient(false);
    const dialog = openCreate();
    expect(within(dialog).getByText(NO_CLIENT)).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
  });
});

describe("New Campaign (notes) a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("Article and posts, with notes typed and the tips open", async () => {
    const { container } = renderNewCampaign();
    fireEvent.change(document.querySelector("textarea")!, { target: { value: "Spring launch notes. ".repeat(3) } });
    const tips = screen.getByRole("button", { name: "Tips for better results" });
    expect(tips).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(tips);
    expect(tips).toHaveAttribute("aria-expanded", "true");
    await expectNoSeriousViolations(container);
  });

  // axe accepts a placeholder as a name; these fields need their visible label (WCAG 1.3.1, 3.3.2).
  it("ties each optional field to its visible label", () => {
    renderNewCampaign();
    expect(screen.getByLabelText("Focus keyword (optional)")).toHaveAttribute("id", "focus-keyword");
    const supporting = screen.getByLabelText("Supporting keywords (optional)");
    expect(supporting).toHaveAccessibleDescription(/Comma-separated/);
    expect(screen.getByLabelText("Target audience (optional)")).toHaveAttribute("id", "target-audience");
  });

  it("Posts only, in Assist mode", async () => {
    mockSearch.value = "type=social_only";
    const { container } = renderNewCampaign();
    const assist = screen.getByRole("radio", { name: /assist my writing/i });
    fireEvent.click(assist);
    expect(assist).toBeChecked();
    await expectNoSeriousViolations(container);
  });

  it("refused: Campaign limit reached", async () => {
    mockCreate.mockRejectedValueOnce(new APIError("You have used all 10 campaigns this month.", "CAMPAIGN_LIMIT_EXCEEDED"));
    const { container } = renderNewCampaign();
    fireEvent.change(document.querySelector("textarea")!, { target: { value: "C".repeat(25) } });
    fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));
    await screen.findByText("You have used all 10 campaigns this month.");
    expect(screen.getByRole("link", { name: "See plans" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("failed to start", async () => {
    mockCreate.mockRejectedValueOnce(new APIError("Something went wrong.", "SERVER_ERROR", 500));
    const { container } = renderNewCampaign();
    fireEvent.change(document.querySelector("textarea")!, { target: { value: "E".repeat(25) } });
    fireEvent.click(screen.getByRole("button", { name: /generate campaign/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/^Something went wrong\.$/);
    await expectNoSeriousViolations(container);
  });
});

describe("New Campaign (notes) sticky submit bar (WCAG 2.4.11)", () => {
  it("sets --sticky-bottom while mounted and clears it on unmount", () => {
    const height = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetHeight")!;
    // jsdom has no layout: only the submit bar is 68px tall.
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
      configurable: true,
      get(this: HTMLElement) {
        return this.matches('[data-testid="brain-dump-submit-area"]') ? 68 : 0;
      },
    });
    try {
      const root = document.documentElement;
      const { unmount } = renderNewCampaign();
      const bar = screen.getByTestId("brain-dump-submit-area");
      expect(bar).toHaveAttribute("data-sticky-bar", "bottom");
      expect(bar).toHaveClass("max-md:sticky");
      expect(root.style.getPropertyValue("--sticky-bottom")).toBe("68px");
      unmount();
      expect(root.style.getPropertyValue("--sticky-bottom")).toBe("");
    } finally {
      Object.defineProperty(HTMLElement.prototype, "offsetHeight", height);
    }
  });
});
