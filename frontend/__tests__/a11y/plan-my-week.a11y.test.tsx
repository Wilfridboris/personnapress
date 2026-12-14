/**
 * Batch 15 (s43): WCAG 2.2 AA axe check of Plan My Week. The settings form,
 * a plan being written, the ready week plan with the real grid and cards, the
 * post edit sheet open, a scheduled plan and a failed plan.
 */
process.env.TZ = "UTC";

import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { RoadmapCampaignSummary, RoadmapStatusResponse } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

const getRoadmap = vi.fn();
const getClient = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
const connections = vi.hoisted(() => ({
  data: {
    items: [
      { platform: "linkedin", connected: true },
      { platform: "x", connected: true },
    ],
  },
}));
vi.mock("@/hooks/usePlatformConnections", () => ({
  usePlatformConnections: () => connections,
}));
vi.mock("@/components/campaigns/VoiceBrainDump", () => ({ VoiceBrainDump: () => null }));
vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    detail: Record<string, unknown> | undefined;
    constructor(message: string, code: string, status = 0, detail?: Record<string, unknown>) {
      super(message);
      this.code = code;
      this.status = status;
      this.detail = detail;
    }
  }
  return {
    APIError,
    clientsApi: { get: (...args: unknown[]) => getClient(...args) },
    subscriptionsApi: {
      getMe: vi.fn(async () => ({
        status: "active",
        plan_limits: { image_gens: 10, roadmaps: 5 },
        image_gen_used: 2,
        roadmaps_used: 1,
      })),
    },
    roadmapsApi: {
      get: (...args: unknown[]) => getRoadmap(...args),
      approve: vi.fn(),
      patchConfig: vi.fn(),
      create: vi.fn(),
      uploadCampaignImage: vi.fn(),
    },
    campaignsApi: { reject: vi.fn(), restore: vi.fn(), patch: vi.fn() },
  };
});

import { PlanMyWeekClient } from "@/components/roadmap/PlanMyWeekClient";
import { RoadmapReviewClient } from "@/components/roadmap/RoadmapReviewClient";
import { ToastContainer } from "@/components/ui/Toast";
import { resetStickyFootersForTest } from "@/hooks/useStickyFooter";
import { useUIStore } from "@/lib/stores/useUIStore";


function post(id: string, overrides: Partial<RoadmapCampaignSummary> = {}): RoadmapCampaignSummary {
  return {
    id,
    campaign_type: "linkedin",
    platform_hint: "linkedin",
    x_post: null,
    linkedin_post: `A LinkedIn post about pricing, number ${id}.`,
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "pending_approval",
    scheduled_for: "2026-12-08T09:00:00",
    schedulable: true,
    ...overrides,
  };
}

const READY_POSTS: RoadmapCampaignSummary[] = [
  post("c1", { image_url: "https://img.example/c1.png" }),
  post("c2", {
    campaign_type: "social",
    platform_hint: "x",
    linkedin_post: null,
    x_post: "A short post for X.",
    scheduled_for: "2026-12-09T13:00:00",
  }),
  post("c3", {
    campaign_type: "blog_full",
    platform_hint: "blog_full",
    linkedin_post: null,
    blog_title: "How we price a week of work",
    scheduled_for: "2026-12-10T09:00:00",
  }),
  post("c4", { status: "rejected", scheduled_for: null }),
];

function roadmap(status: RoadmapStatusResponse["status"], campaigns: RoadmapCampaignSummary[] = READY_POSTS): RoadmapStatusResponse {
  return {
    id: "r1",
    client_id: "client-1",
    status,
    error_message: status === "failed" ? "The plan could not be written." : null,
    generate_images: true,
    skip_blog: false,
    week_start_date: "2026-12-07",
    campaigns,
  };
}

function wrap(ui: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      {ui}
      <ToastContainer />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  getRoadmap.mockReset();
  getClient.mockReset();
  getClient.mockResolvedValue({
    id: "client-1",
    roadmap_config: {
      linkedin_count: 2,
      twitter_count: 1,
      facebook_count: 0,
      instagram_count: 0,
      blog_enabled: true,
      images_enabled: true,
    },
  });
  useUIStore.setState({ toasts: [] });
});
afterEach(() => {
  resetStickyFootersForTest();
});

describe("Plan My Week a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("settings form", async () => {
    const { container } = wrap(<PlanMyWeekClient />);
    await waitFor(() => expect(screen.getByRole("switch", { name: "LinkedIn" })).toHaveAttribute("aria-checked", "true"));
    await expectNoSeriousViolations(container);
  });

  it("settings form with the settings disclosure open", async () => {
    const { container } = wrap(<PlanMyWeekClient />);
    await waitFor(() => expect(screen.getByRole("switch", { name: "LinkedIn" })).toHaveAttribute("aria-checked", "true"));
    // The disclosure itself (the saved-state shortcut of the same name has no aria-expanded).
    const disclosure = screen
      .getAllByRole("button", { name: "Week plan settings" })
      .find((b) => b.hasAttribute("aria-expanded"))!;
    if (disclosure.getAttribute("aria-expanded") !== "true") fireEvent.click(disclosure);
    expect(disclosure).toHaveAttribute("aria-expanded", "true");
    await expectNoSeriousViolations(container);
  });

  it("a week plan being written", async () => {
    getRoadmap.mockResolvedValue(roadmap("generating", [post("c1")]));
    const { container } = wrap(<RoadmapReviewClient roadmapId="r1" />);
    await screen.findByText(/LinkedIn/);
    await expectNoSeriousViolations(container);
  });

  it("the ready week plan with its approve footer", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    const { container } = wrap(<RoadmapReviewClient roadmapId="r1" />);
    await screen.findByRole("button", { name: /^Schedule/ });
    await screen.findAllByRole("button", { name: /Edit LinkedIn post/ });
    // Content images carry their own alt text (kit 4.14), never an empty one.
    const images = Array.from(container.querySelectorAll("img"));
    expect(images.length).toBeGreaterThan(0);
    for (const img of images) expect(img.getAttribute("alt")?.trim()).toBeTruthy();
    await expectNoSeriousViolations(container);
  });

  it("the ready week plan with the post edit sheet open", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    wrap(<RoadmapReviewClient roadmapId="r1" />);
    const [edit] = await screen.findAllByRole("button", { name: /Edit LinkedIn post/ });
    fireEvent.click(edit);
    await screen.findByRole("dialog");
    await expectNoSeriousViolations(document.body);
  });

  it("a scheduled week plan", async () => {
    getRoadmap.mockResolvedValue(
      roadmap(
        "approved",
        READY_POSTS.map((p) => ({ ...p, status: p.status === "rejected" ? p.status : "approved", schedulable: false })),
      ),
    );
    const { container } = wrap(<RoadmapReviewClient roadmapId="r1" />);
    await screen.findByRole("link", { name: "Open calendar" });
    await expectNoSeriousViolations(container);
  });

  it("a failed week plan", async () => {
    getRoadmap.mockResolvedValue(roadmap("failed", []));
    const { container } = wrap(<RoadmapReviewClient roadmapId="r1" />);
    await waitFor(() => expect(getRoadmap).toHaveBeenCalled());
    await waitFor(() => expect(container.querySelector("h1")).not.toBeNull());
    await expectNoSeriousViolations(container);
  });
});

describe("Plan My Week sticky bars (WCAG 2.4.11)", { timeout: A11Y_TIMEOUT }, () => {
  it("the approve footer sets --sticky-bottom while it is on screen", async () => {
    const root = document.documentElement;
    // Only the footer has a height, and (jsdom has no Tailwind) the computed
    // `position: fixed` its classes give it: nothing else can supply the 72px.
    const isFooter = (el: Element) => el instanceof HTMLElement && el.matches("[data-sticky-bar='bottom']");
    const height = vi
      .spyOn(HTMLElement.prototype, "offsetHeight", "get")
      .mockImplementation(function (this: HTMLElement) {
        return isFooter(this) ? 72 : 0;
      });
    const realStyle = window.getComputedStyle.bind(window);
    const style = vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) => {
      const computed = realStyle(el, pseudo);
      if (!isFooter(el)) return computed;
      return new Proxy(computed, {
        get: (target, key) => (key === "position" ? "fixed" : Reflect.get(target, key as string)),
      });
    });
    try {
      getRoadmap.mockResolvedValue(roadmap("ready"));
      const { unmount } = wrap(<RoadmapReviewClient roadmapId="r1" />);
      await screen.findByRole("button", { name: /^Schedule/ });
      expect(document.querySelectorAll("[data-sticky-bar='bottom']")).toHaveLength(1);
      await waitFor(() => expect(root.style.getPropertyValue("--sticky-bottom")).toBe("72px"));
      unmount();
      expect(root.style.getPropertyValue("--sticky-bottom")).toBe("");
    } finally {
      height.mockRestore();
      style.mockRestore();
    }
  });
});
