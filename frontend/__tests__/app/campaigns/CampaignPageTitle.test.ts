import { afterEach, describe, expect, it, vi } from "vitest";

// The Campaign page tab title matches its H1 (lib/campaignTitle.ts): the
// Campaign title, "Writing" while written, else "Untitled Campaign"; "Campaign"
// when the Campaign could not load (Kit section 1, Epic 34 s14).
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined }),
}));
vi.mock("@/app/(app)/campaigns/[id]/ApprovalGateClient", () => ({ ApprovalGateClient: () => null }));
vi.mock("@/app/(app)/campaigns/[id]/GenerationGate", () => ({ GenerationGate: () => null }));
vi.mock("@/components/campaigns/CampaignOriginNote", () => ({ CampaignOriginNote: () => null }));

import { generateMetadata } from "@/app/(app)/campaigns/[id]/page";

function respondWith(campaign: Record<string, unknown> | null) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      campaign
        ? new Response(JSON.stringify(campaign), { status: 200 })
        : new Response("{}", { status: 404 })
    )
  );
}

async function titleFor(campaign: Record<string, unknown> | null) {
  respondWith(campaign);
  const metadata = await generateMetadata({
    params: Promise.resolve({ id: "c1" }),
    searchParams: Promise.resolve({}),
  });
  return metadata.title;
}

const base = {
  id: "c1",
  status: "pending_approval",
  blog_html: null,
  x_post: null,
  linkedin_post: null,
  instagram_caption: null,
  facebook_post: null,
  threads_post: null,
  origin: null,
};

describe("Campaign page tab title", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uses the article title, decoded", async () => {
    expect(await titleFor({ ...base, blog_html: "<h1>Spring <em>launch</em> &amp; more</h1><p>Body</p>" })).toBe(
      "Spring launch & more",
    );
  });

  it("uses the clip title when there is no article", async () => {
    expect(
      await titleFor({ ...base, x_post: "Words", origin: { type: "clip", title: "Keynote opener" } })
    ).toBe("Keynote opener");
  });

  it("uses the first post text when there is no article or clip title", async () => {
    expect(await titleFor({ ...base, threads_post: "Threads words" })).toBe("Threads words");
  });

  it("says Writing only while the text is being written", async () => {
    expect(await titleFor({ ...base, generation_job_status: "in_progress" })).toBe("Writing");
  });

  it("falls back to Untitled Campaign, and Campaign when it could not load", async () => {
    expect(await titleFor({ ...base, status: "failed", generation_job_status: "failed" })).toBe("Untitled Campaign");
    expect(await titleFor(null)).toBe("Campaign");
  });
});
