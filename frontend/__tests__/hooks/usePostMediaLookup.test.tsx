import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { usePostMediaLookup } from "@/hooks/usePostMediaLookup";
import { readyLine } from "@/lib/readyLine";
import { ReadyLine } from "@/components/campaigns/ReadyLine";
import type { CampaignPostFormatState } from "@/lib/types";

// The media and video queries the Media tray keeps, answered by mocked API calls.
vi.mock("@/lib/api", () => ({
  campaignMediaApi: { list: vi.fn() },
  campaignVideosApi: { list: vi.fn() },
}));

const reel: CampaignPostFormatState = {
  platform: "instagram",
  post_format: "reel",
  available_formats: ["feed", "reel"],
  locked: false,
  media_refs: ["vid-1"],
  validation: { valid: true, messages: [] },
};

/** The card's ready line, built from the tray's items as the destination card does. */
function CardReadyLine({ state }: { state: CampaignPostFormatState }) {
  const media = usePostMediaLookup("camp-1");
  return <ReadyLine line={readyLine(state, { media })} />;
}

function renderLine(state: CampaignPostFormatState) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CardReadyLine state={state} />
    </QueryClientProvider>,
  );
}

async function mockVideo(status: string) {
  const { campaignMediaApi, campaignVideosApi } = await import("@/lib/api");
  vi.mocked(campaignMediaApi.list).mockResolvedValue({
    items: [{ id: "img-1", url: "https://cdn.example/img-1.jpg", alt: "Cover" }],
  } as never);
  vi.mocked(campaignVideosApi.list).mockResolvedValue({
    items: [{ id: "vid-1", filename: "launch.mp4", status, metadata: { duration_seconds: 24 } }],
  } as never);
}

describe("ready line through usePostMediaLookup (acceptance criterion 1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("names a ready Reel with its video length from the video query", async () => {
    await mockVideo("ready");
    renderLine(reel);
    expect(await screen.findByText("Ready: Reel with a 0:24 video.")).toBeInTheDocument();
  });

  it("waits while the Reel's video is still processing", async () => {
    await mockVideo("processing");
    const { container } = renderLine(reel);
    expect(await screen.findByText("Waiting for the video to finish processing.")).toBeInTheDocument();
    expect(container.querySelector("[data-ready-line]")).toHaveAttribute("data-ready-line", "waiting");
  });
});
