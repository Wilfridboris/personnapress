import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ClientResponse } from "@/lib/types";

const patchConfig = vi.fn();
const createRoadmap = vi.fn();
// The browser zone the component reads (undefined: the browser reports none).
const zone = vi.hoisted(() => ({ value: "America/New_York" as string | undefined }));
const quota = vi.hoisted(() => ({ limit: 10, used: 0, roadmapsUsed: 0 }));
// What the server stores: a save changes it, a refetch returns it.
const stored = vi.hoisted(() => ({
  config: {
    linkedin_count: 2,
    twitter_count: 0,
    facebook_count: 0,
    instagram_count: 0,
    blog_enabled: true,
    images_enabled: true,
  } as Record<string, unknown>,
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
// A stable result, as the real query hook returns between renders.
const connections = vi.hoisted(() => ({ data: { items: [{ platform: "linkedin", connected: true }] } }));
vi.mock("@/hooks/usePlatformConnections", () => ({
  usePlatformConnections: () => connections,
}));
vi.mock("@/components/campaigns/VoiceBrainDump", () => ({ VoiceBrainDump: () => null }));
vi.mock("@/lib/utcDate", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/utcDate")>()),
  browserTimeZone: () => zone.value,
}));
vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  }
  return {
    APIError,
    clientsApi: {
      get: vi.fn(async () => ({ id: "client-1", roadmap_config: { ...stored.config } })),
    },
    subscriptionsApi: {
      getMe: vi.fn(async () => ({
        plan_limits: { image_gens: quota.limit, roadmaps: 5 },
        image_gen_used: quota.used,
        roadmaps_used: quota.roadmapsUsed,
      })),
    },
    roadmapsApi: { patchConfig: (...args: unknown[]) => patchConfig(...args), create: (...args: unknown[]) => createRoadmap(...args) },
  };
});

import { PlanMyWeekClient } from "@/components/roadmap/PlanMyWeekClient";
import { APIError } from "@/lib/api";

function renderClient() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <PlanMyWeekClient />
    </QueryClientProvider>
  );
  return queryClient;
}

async function waitForConfigLoaded() {
  // LinkedIn count from the stored config is applied to the spinner.
  await waitFor(() => expect(screen.getByRole("switch", { name: "LinkedIn" })).toHaveAttribute("aria-checked", "true"));
}

describe("PlanMyWeekClient Save settings", () => {
  beforeEach(() => {
    patchConfig.mockReset();
    createRoadmap.mockReset();
    zone.value = "America/New_York";
    quota.limit = 10;
    quota.used = 0;
    quota.roadmapsUsed = 0;
    stored.config = { ...stored.config, linkedin_count: 2, twitter_count: 0, blog_enabled: true, images_enabled: true };
  });

  it("saves the mapped config, shows Saved and updates the client query", async () => {
    const queryClient = renderClient();
    await waitForConfigLoaded();
    fireEvent.click(screen.getByRole("switch", { name: "Blog post" }));
    const saved = {
      linkedin_count: 2,
      twitter_count: 0,
      facebook_count: 0,
      instagram_count: 0,
      blog_enabled: false,
      images_enabled: true,
      timezone: "America/New_York",
    };
    patchConfig.mockImplementation(async (_id: string, config: Record<string, unknown>) => {
      stored.config = config;
      return { roadmap_config: config };
    });

    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument());
    expect(patchConfig).toHaveBeenCalledWith("client-1", saved);
    expect(queryClient.getQueryData<ClientResponse>(["client", "client-1"])?.roadmap_config).toEqual(saved);
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
  });

  it("shows the error copy and keeps the panel open when the save fails", async () => {
    renderClient();
    await waitForConfigLoaded();
    patchConfig.mockRejectedValue(new Error("boom"));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not save your settings. Try again.");
    expect(screen.getByRole("button", { name: "Save settings" })).toBeInTheDocument();
    expect(screen.queryByText("Saved")).not.toBeInTheDocument();
  });

  it("explains the 409 while a plan is generating", async () => {
    renderClient();
    await waitForConfigLoaded();
    patchConfig.mockRejectedValue(new APIError("Busy", "PLAN_GENERATING", 409));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Settings apply to your next plan. Wait until this one is ready."
    );
  });

  it("explains a short image quota with the real numbers", async () => {
    quota.limit = 10;
    quota.used = 9; // 1 left for 3 posts (2 LinkedIn and the blog)
    renderClient();
    expect(
      await screen.findByText("You have 1 generated image left this cycle, so 1 of your 3 posts will get one.")
    ).toBeInTheDocument();
  });

  it("stores the image preference even when the quota is used up", async () => {
    quota.limit = 10;
    quota.used = 10;
    renderClient();
    await waitForConfigLoaded();
    await screen.findByText("(quota reached)");
    patchConfig.mockResolvedValue({ roadmap_config: {} });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(patchConfig).toHaveBeenCalled());
    expect(patchConfig.mock.calls[0][1]).toMatchObject({ images_enabled: true });
  });

  it("points the image quota Upgrade link at the plan picker", async () => {
    quota.limit = 10;
    quota.used = 10;
    renderClient();
    await screen.findByText("(quota reached)");
    expect(screen.getByRole("link", { name: "Upgrade" })).toHaveAttribute(
      "href",
      "/account#choose-plan",
    );
  });

  it("points the Plan My Week limit Upgrade your plan link at the plan picker", async () => {
    quota.roadmapsUsed = 5;
    renderClient();
    await screen.findByText(/You have used all your Plan My Week plans/);
    expect(screen.getByRole("link", { name: "Upgrade your plan" })).toHaveAttribute(
      "href",
      "/account#choose-plan",
    );
  });

  it("names the steppers by platform, at 44px, with the value announced", async () => {
    renderClient();
    await waitForConfigLoaded();
    const fewer = screen.getByRole("button", { name: "Fewer LinkedIn posts" });
    const more = screen.getByRole("button", { name: "More LinkedIn posts" });
    expect(fewer.className).toContain("size-11");
    expect(more.className).toContain("size-11");
    // The value sits between the two named buttons and is announced politely.
    const value = more.previousElementSibling as HTMLElement;
    expect(value).toHaveAttribute("aria-live", "polite");
    expect(value).not.toHaveAttribute("role");
    expect(value).toHaveTextContent("2 LinkedIn posts");
    fireEvent.click(more);
    expect(value).toHaveTextContent("3 LinkedIn posts");
    expect(screen.queryByRole("button", { name: "Decrease" })).not.toBeInTheDocument();
  });

  it("gives the toggles a 44px hit area and the chevron its expanded state", async () => {
    renderClient();
    await waitForConfigLoaded();
    expect(screen.getByRole("switch", { name: "LinkedIn" }).className).toContain("min-h-[44px]");
    const chevron = screen.getByRole("button", { name: "Plan settings" });
    expect(chevron).toHaveAttribute("aria-expanded", "true");
    const panel = document.getElementById(chevron.getAttribute("aria-controls")!);
    expect(panel).not.toBeNull();
    fireEvent.click(chevron);
    expect(chevron).toHaveAttribute("aria-expanded", "false");
    expect(panel).toHaveAttribute("hidden");
  });

  it("uses the Plan My Week names", async () => {
    renderClient();
    expect(screen.getByRole("heading", { level: 1, name: "Plan My Week" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to plans" })).toBeInTheDocument();
  });

  it("turns X off when it is not connected, and saves 0 X posts", async () => {
    stored.config = { ...stored.config, twitter_count: 3 };
    renderClient();
    await waitForConfigLoaded();
    const x = screen.getByRole("switch", { name: "X / Twitter" });
    expect(x).toHaveAttribute("aria-checked", "false");
    expect(x).toBeDisabled();
    expect(screen.queryByRole("button", { name: "More X posts" })).not.toBeInTheDocument();
    patchConfig.mockResolvedValue({ roadmap_config: {} });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(patchConfig).toHaveBeenCalled());
    expect(patchConfig.mock.calls[0][1]).toMatchObject({ twitter_count: 0, linkedin_count: 2 });
  });

  it("sends no zone on Save when the browser reports none", async () => {
    zone.value = undefined;
    renderClient();
    await waitForConfigLoaded();
    patchConfig.mockResolvedValue({ roadmap_config: {} });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(patchConfig).toHaveBeenCalled());
    expect(patchConfig.mock.calls[0][1]).not.toHaveProperty("timezone");
  });

  it("saves again without the zone when the server refuses it", async () => {
    renderClient();
    await waitForConfigLoaded();
    patchConfig
      .mockRejectedValueOnce(new APIError("Unknown time zone.", "VALIDATION_ERROR", 422))
      .mockImplementationOnce(async (_id: string, config: Record<string, unknown>) => ({ roadmap_config: config }));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument());
    expect(patchConfig).toHaveBeenCalledTimes(2);
    expect(patchConfig.mock.calls[0][1]).toMatchObject({ timezone: "America/New_York" });
    expect(patchConfig.mock.calls[1][1]).not.toHaveProperty("timezone");
    expect(patchConfig.mock.calls[1][1]).toMatchObject({ linkedin_count: 2 });
  });

  it("does not retry a 422 Save that carried no zone", async () => {
    zone.value = undefined;
    renderClient();
    await waitForConfigLoaded();
    patchConfig.mockRejectedValue(new APIError("Bad", "VALIDATION_ERROR", 422));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not save your settings. Try again.");
    expect(patchConfig).toHaveBeenCalledTimes(1);
  });

  async function submitPlan() {
    await waitForConfigLoaded();
    fireEvent.change(screen.getByRole("textbox", { name: "What's on your mind this week?" }), {
      target: { value: "A week of posts about our spring launch and the new pricing page." },
    });
    const submit = screen.getByRole("button", { name: "Plan My Week" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
  }

  it("leaves the zone out of create when the browser reports none", async () => {
    zone.value = undefined;
    createRoadmap.mockResolvedValue({ roadmap_id: "roadmap-1", job_id: "roadmap-1" });
    renderClient();
    await submitPlan();
    await waitFor(() => expect(createRoadmap).toHaveBeenCalled());
    expect(createRoadmap.mock.calls[0][0]).not.toHaveProperty("timezone");
  });

  it("creates again without the zone when the server refuses it", async () => {
    createRoadmap
      .mockRejectedValueOnce(new APIError("Unknown time zone.", "VALIDATION_ERROR", 422))
      .mockResolvedValueOnce({ roadmap_id: "roadmap-1", job_id: "roadmap-1" });
    renderClient();
    await submitPlan();
    await waitFor(() => expect(createRoadmap).toHaveBeenCalledTimes(2));
    expect(createRoadmap.mock.calls[0][0]).toMatchObject({ timezone: "America/New_York" });
    expect(createRoadmap.mock.calls[1][0]).not.toHaveProperty("timezone");
    expect(createRoadmap.mock.calls[1][0]).toMatchObject({ client_id: "client-1", linkedin_count: 2 });
  });

  it("sends the browser zone when it creates a plan", async () => {
    createRoadmap.mockResolvedValue({ roadmap_id: "roadmap-1", job_id: "roadmap-1" });
    renderClient();
    await waitForConfigLoaded();
    fireEvent.change(screen.getByRole("textbox", { name: "What's on your mind this week?" }), {
      target: { value: "A week of posts about our spring launch and the new pricing page." },
    });
    const submit = screen.getByRole("button", { name: "Plan My Week" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    await waitFor(() => expect(createRoadmap).toHaveBeenCalled());
    expect(createRoadmap.mock.calls[0][0]).toMatchObject({
      client_id: "client-1",
      linkedin_count: 2,
      timezone: "America/New_York",
    });
  });
});
