/** Story 31.10: "Create Campaign" in the export panel, with a fake API. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { ClipCampaignApi, ClipCampaignPreview } from "@/lib/clipping/campaignApi";
import { ClipCampaignAction } from "@/components/clipping/export/ClipCampaignAction";

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    status: "accepted",
    title: "My clip",
    export_state: "exported",
    export_stale: false,
    export: { id: "e1" },
    campaign_id: null,
    ...over,
  } as unknown as Clip;
}

const PREVIEW: ClipCampaignPreview = {
  campaign_id: null,
  can_create: true,
  refusal: null,
  platforms: [{ platform: "instagram", post_format: "reel", label: "Instagram Reel" }],
  skipped: [{ platform: "threads", label: "Threads", reason: "Threads does not take a video post yet." }],
};

function makeApi(over: Partial<ClipCampaignApi> = {}): ClipCampaignApi {
  return {
    preview: vi.fn(async () => PREVIEW),
    create: vi.fn(async () => ({
      campaign_id: "camp1",
      job_id: "job1",
      platforms: PREVIEW.platforms,
      skipped: PREVIEW.skipped,
      clip: clip({ campaign_id: "camp1" }),
    })),
    ...over,
  };
}

function setup(c: Clip = clip(), api = makeApi()) {
  const onClipChange = vi.fn();
  const view = render(<ClipCampaignAction clientId="cl" recordingId="r1" clip={c} onClipChange={onClipChange} api={api} />);
  return { api, onClipChange, view };
}

describe("ClipCampaignAction", () => {
  it("shows the platforms and skipped reasons before confirming, then links to the new Campaign", async () => {
    const { api, onClipChange } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    const heading = await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(screen.getByText("Instagram Reel")).toBeTruthy();
    expect(screen.getByText(/Threads does not take a video post yet/)).toBeTruthy();
    expect(screen.getByText(/Nothing is published until you approve it/)).toBeTruthy();
    expect(api.create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    const link = await screen.findByRole("link", { name: "Open Campaign" });
    expect(link.getAttribute("href")).toBe("/campaigns/camp1");
    expect(api.create).toHaveBeenCalledWith("cl", "r1", "c1");
    expect(onClipChange).toHaveBeenCalledWith(expect.objectContaining({ campaign_id: "camp1" }));
    expect(screen.getByRole("status").textContent).toMatch(/post text is being written/);
    await waitFor(() => expect(document.activeElement).toBe(link));
  });

  it("Cancel returns focus to the start button; a preview that finds a link focuses Open Campaign", async () => {
    const api = makeApi();
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Create Campaign" })));
  });

  it("a preview that already has a Campaign merges the server clip and focuses the link", async () => {
    const server = clip({ campaign_id: "camp7", title: "Newer" });
    const api = makeApi({ preview: vi.fn(async () => ({ ...PREVIEW, campaign_id: "camp7", can_create: false, clip: server })) });
    const { onClipChange } = setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    const link = await screen.findByRole("link", { name: "Open Campaign" });
    expect(link.getAttribute("href")).toBe("/campaigns/camp7");
    expect(onClipChange).toHaveBeenCalledWith(server);
    await waitFor(() => expect(document.activeElement).toBe(link));
    expect(screen.getByRole("status").textContent).toMatch(/already in a Campaign/);
  });

  it("a generic failure shows the plain fallback message", async () => {
    const api = makeApi({ preview: vi.fn(async () => { throw new Error("boom"); }) });
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not be made/);
  });

  it("Escape cancels the confirm step without creating anything", async () => {
    const { api } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    const heading = await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.keyDown(heading, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Make a Campaign from this clip" })).toBeNull());
    expect(api.create).not.toHaveBeenCalled();
  });

  it("a linked clip shows Open Campaign instead of Create", () => {
    setup(clip({ campaign_id: "camp9" }));
    expect(screen.getByRole("link", { name: "Open Campaign" }).getAttribute("href")).toBe("/campaigns/camp9");
    expect(screen.queryByRole("button", { name: "Create Campaign" })).toBeNull();
  });

  it("a stale export asks to export again", () => {
    setup(clip({ export_stale: true }));
    expect(screen.getByText(/Export the clip again to make a Campaign/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create Campaign" })).toBeNull();
  });

  it("renders nothing for a clip that is not exported or is discarded", () => {
    const { view } = setup(clip({ export_state: null }));
    expect(view.container.innerHTML).toBe("");
    view.unmount();
    const second = setup(clip({ status: "discarded" as Clip["status"] }));
    expect(second.view.container.innerHTML).toBe("");
  });

  it("a click that lost the race links to the Campaign made first", async () => {
    const api = makeApi({
      create: vi.fn(async () => {
        throw new APIError("This clip already has a Campaign.", "CLIP_ALREADY_IN_CAMPAIGN", 409);
      }),
      preview: vi
        .fn()
        .mockResolvedValueOnce(PREVIEW)
        .mockResolvedValueOnce({ ...PREVIEW, campaign_id: "other", can_create: false }),
    });
    const { onClipChange } = setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    await waitFor(() => expect(onClipChange).toHaveBeenCalledWith(expect.objectContaining({ campaign_id: "other" })));
  });

  it("shows the server refusal in plain words", async () => {
    const api = makeApi({
      preview: vi.fn(async () => ({
        ...PREVIEW,
        can_create: false,
        refusal: { code: "EXPORT_STALE", message: "This clip changed after its export. Export it again, then make the Campaign." },
      })),
    });
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Export it again/);
  });

  it("shows a plain error when creating fails", async () => {
    const api = makeApi({
      create: vi.fn(async () => {
        throw new APIError("We could not attach the video right now. Try again in a moment.", "STORAGE_UNAVAILABLE", 503);
      }),
    });
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not attach the video/);
  });
});
