import { describe, expect, it, vi } from "vitest";

const fetchAPI = vi.fn(async () => ({}));
vi.mock("@/lib/api", () => ({ fetchAPI: (...args: unknown[]) => (fetchAPI as (...a: unknown[]) => unknown)(...args) }));

import { clipCampaignApi } from "@/lib/clipping/campaignApi";
import { createdSummary } from "@/components/clipping/export/ClipCampaignAction";

describe("clipCampaignApi.create (Story 31.12)", () => {
  it("sends the chosen platforms as the top-level JSON body", async () => {
    await clipCampaignApi.create("c 1", "r1", "k1", ["instagram", "linkedin"]);
    const [path, init] = fetchAPI.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe("/clients/c%201/recordings/r1/clips/k1/campaign");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ platforms: ["instagram", "linkedin"] });
  });

  it("sends no body when nothing is chosen (server default)", async () => {
    fetchAPI.mockClear();
    await clipCampaignApi.create("c1", "r1", "k1");
    const [, init] = fetchAPI.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.body).toBeUndefined();
  });

  it("summarises where the video and the text went", () => {
    expect(
      createdSummary({
        campaign_id: "x",
        job_id: "j",
        platforms: [{ platform: "instagram", post_format: "reel", label: "Instagram Reel" }],
        text_only: [{ platform: "linkedin", label: "LinkedIn", reason: "r" }],
        skipped: [],
        clip: {} as never,
      }),
    ).toBe("Video on Instagram Reel. Text only on LinkedIn. ");
  });
});

describe("proxy public routes", () => {
  it("lets a signed-out visitor reach the clip maker page and sends the Clips area to login", async () => {
    vi.stubEnv("JWT_SECRET", "test-only-secret");
    const { proxy } = await import("@/proxy");
    const { NextRequest } = await import("next/server");
    const open = await proxy(new NextRequest("http://localhost/ai-video-clip-maker"));
    expect(open.headers.get("location")).toBeNull();
    const closed = await proxy(new NextRequest("http://localhost/clients/c1/clips"));
    expect(closed.headers.get("location")).toMatch(/\/login$/);
    vi.unstubAllEnvs();
  });
});
