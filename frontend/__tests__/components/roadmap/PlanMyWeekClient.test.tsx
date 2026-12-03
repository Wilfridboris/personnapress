import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ClientResponse } from "@/lib/types";

const patchConfig = vi.fn();
const quota = vi.hoisted(() => ({ limit: 10, used: 0 }));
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
        roadmaps_used: 0,
      })),
    },
    roadmapsApi: { patchConfig: (...args: unknown[]) => patchConfig(...args), create: vi.fn() },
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
    quota.limit = 10;
    quota.used = 0;
    stored.config = { ...stored.config, linkedin_count: 2, blog_enabled: true, images_enabled: true };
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
});
