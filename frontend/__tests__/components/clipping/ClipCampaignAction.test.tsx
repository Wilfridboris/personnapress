/** Story 31.10, s41: the Post step, "Make a Campaign from this clip", with a fake API. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { ClipCampaignApi, ClipCampaignPreview } from "@/lib/clipping/campaignApi";
import { ClipCampaignAction, defaultChosenPlatforms } from "@/components/clipping/export/ClipCampaignAction";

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
  skipped: [
    { platform: "linkedin", label: "LinkedIn", reason: "LinkedIn Video: The video is too long.", text_only: true },
    { platform: "facebook_page", label: "Facebook Page", reason: "Facebook Reel: too long.", text_only: false },
  ],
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

const START = "Make a Campaign from this clip";

function setup(
  c: Clip = clip(),
  api = makeApi(),
  extra: { onShowExport?: () => void; loadCampaignTitle?: (id: string) => Promise<string> } = {},
) {
  const onClipChange = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  const loadCampaignTitle = extra.loadCampaignTitle ?? vi.fn(() => new Promise<string>(() => {}));
  const view = render(
    <ClipCampaignAction
      clientId="cl"
      recordingId="r1"
      clip={c}
      onClipChange={onClipChange}
      api={api}
      onShowExport={extra.onShowExport}
      loadCampaignTitle={loadCampaignTitle}
    />,
    {
      wrapper: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
    },
  );
  return { api, onClipChange, view, invalidate };
}

describe("ClipCampaignAction", () => {
  it("shows the platforms and skipped reasons before confirming, then links to the new Campaign", async () => {
    const { api, onClipChange, invalidate } = setup();
    fireEvent.click(screen.getByRole("button", { name: START }));
    const heading = await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(screen.getByText("Instagram Reel")).toBeTruthy();
    expect(screen.getByText(/LinkedIn Video: The video is too long/)).toBeTruthy();
    expect(
      screen.getByText(
        "This step does not publish anything. The Campaign waits for approval. We delete videos 7 days after they are posted. To keep a copy, use Download in the Export step.",
      ),
    ).toBeTruthy();
    expect(api.create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    const link = await screen.findByRole("link", { name: "Open Campaign" });
    expect(link.getAttribute("href")).toBe("/campaigns/camp1");
    expect(api.create).toHaveBeenCalledWith("cl", "r1", "c1", ["instagram"]);
    expect(onClipChange).toHaveBeenCalledWith(expect.objectContaining({ campaign_id: "camp1" }));
    // The Dashboard and the Content list read ["campaigns"].
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
    expect(screen.getByRole("status").textContent).toMatch(/post text is being written/);
    await waitFor(() => expect(document.activeElement).toBe(link));
  });

  it("Cancel returns focus to the start button; a preview that finds a link focuses Open Campaign", async () => {
    const api = makeApi();
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: START }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: START })));
  });

  it("a preview that already has a Campaign merges the server clip and focuses the link", async () => {
    const server = clip({ campaign_id: "camp7", title: "Newer" });
    const api = makeApi({ preview: vi.fn(async () => ({ ...PREVIEW, campaign_id: "camp7", can_create: false, clip: server })) });
    const { onClipChange } = setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: START }));
    const link = await screen.findByRole("link", { name: "Open Campaign" });
    expect(link.getAttribute("href")).toBe("/campaigns/camp7");
    expect(onClipChange).toHaveBeenCalledWith(server);
    await waitFor(() => expect(document.activeElement).toBe(link));
    expect(screen.getByRole("status").textContent).toMatch(/already in a Campaign/);
  });

  it("a generic failure shows the plain fallback message", async () => {
    const api = makeApi({ preview: vi.fn(async () => { throw new Error("boom"); }) });
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: START }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not be made/);
  });

  it("Escape cancels the confirm step without creating anything", async () => {
    const { api } = setup();
    fireEvent.click(screen.getByRole("button", { name: START }));
    const heading = await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.keyDown(heading, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Make a Campaign from this clip" })).toBeNull());
    expect(api.create).not.toHaveBeenCalled();
  });

  it("a linked clip reads In a Campaign: {title}, linking to it, instead of offering a new one", async () => {
    const loadCampaignTitle = vi.fn(async () => "Spring launch");
    setup(clip({ campaign_id: "camp9" }), makeApi(), { loadCampaignTitle });
    const link = await screen.findByRole("link", { name: "Spring launch" });
    expect(link.getAttribute("href")).toBe("/campaigns/camp9");
    expect(link.closest("p")?.textContent).toBe("In a Campaign: Spring launch");
    expect(loadCampaignTitle).toHaveBeenCalledWith("camp9");
    expect(screen.queryByRole("button", { name: START })).toBeNull();
  });

  it("a linked clip still links to its Campaign while the title cannot be read", () => {
    setup(clip({ campaign_id: "camp9" }), makeApi(), { loadCampaignTitle: vi.fn(async () => Promise.reject(new Error("x"))) });
    expect(screen.getByRole("link", { name: "Open Campaign" }).getAttribute("href")).toBe("/campaigns/camp9");
  });

  it("a stale export asks to export again and offers the Export step", () => {
    const onShowExport = vi.fn();
    setup(clip({ export_stale: true }), makeApi(), { onShowExport });
    expect(screen.getByText(/Export the clip again to make a Campaign/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: START })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Go to Export" }));
    expect(onShowExport).toHaveBeenCalled();
  });

  it("without an export reads Export the clip first, with the way to the Export step", () => {
    const onShowExport = vi.fn();
    const { api } = setup(clip({ export_state: null }), makeApi(), { onShowExport });
    expect(screen.getByText("Export the clip first.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: START })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Go to Export" }));
    expect(onShowExport).toHaveBeenCalled();
    expect(api.preview).not.toHaveBeenCalled();
  });

  it("a deleted Campaign reads This Campaign no longer exists, without a link", async () => {
    const loadCampaignTitle = vi.fn(async () => {
      throw new APIError("Not found", "NOT_FOUND", 404);
    });
    setup(clip({ campaign_id: "camp9" }), makeApi(), { loadCampaignTitle });
    expect(await screen.findByText("This Campaign no longer exists.")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
    expect(loadCampaignTitle).toHaveBeenCalledTimes(1); // a 404 is not retried
  });

  it("says when the export is running or failed, with the way to the Export step", () => {
    const onShowExport = vi.fn();
    const { view } = setup(clip({ export_state: "exporting" }), makeApi(), { onShowExport });
    expect(screen.getByText("The export is running.")).toBeTruthy();
    view.unmount();
    setup(clip({ export_state: "failed" }), makeApi(), { onShowExport });
    expect(screen.getByText("The export failed. Export again.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Go to Export" }));
    expect(onShowExport).toHaveBeenCalled();
  });

  it("a discarded clip asks to restore it first", () => {
    setup(clip({ status: "discarded" as Clip["status"] }));
    expect(screen.getByText("This clip was discarded. Restore it to post it.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: START })).toBeNull();
  });

  it("the start is the one primary action of the step", () => {
    setup();
    const start = screen.getByRole("button", { name: START });
    expect(start.className).toMatch(/shadow-brutal/);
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
    fireEvent.click(screen.getByRole("button", { name: START }));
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
    fireEvent.click(screen.getByRole("button", { name: START }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Export it again/);
  });

  it("shows a plain error when creating fails", async () => {
    const api = makeApi({
      create: vi.fn(async () => {
        throw new APIError("We could not attach the video right now. Try again in a moment.", "STORAGE_UNAVAILABLE", 503);
      }),
    });
    setup(clip(), api);
    fireEvent.click(screen.getByRole("button", { name: START }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not attach the video/);
  });

  it("never ticks YouTube by itself", () => {
    const youtube = { platform: "youtube", post_format: "short", label: "YouTube Short" };
    const preview = { ...PREVIEW, platforms: [...PREVIEW.platforms, youtube] } as Parameters<typeof defaultChosenPlatforms>[0];
    expect(defaultChosenPlatforms(preview)).toEqual(["instagram"]);
  });

  it("ticks the video platforms, leaves text-only ones unticked with their reason, and sends the choice", async () => {
    const { api } = setup();
    fireEvent.click(screen.getByRole("button", { name: START }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    expect(screen.getByRole("group", { name: "Choose where it goes" })).toBeInTheDocument();
    const ig = screen.getByRole("checkbox", { name: "Instagram Reel" });
    const li = screen.getByRole("checkbox", { name: "LinkedIn" });
    const fb = screen.getByRole("checkbox", { name: "Facebook Page" });
    expect(ig).toBeChecked();
    expect(li).not.toBeChecked();
    expect(screen.getByText(/Text only, without the video/)).toBeTruthy();
    expect(li).toHaveAccessibleDescription(/too long/);
    // A platform that cannot post text alone cannot be ticked, and says why.
    expect(fb).toHaveAttribute("aria-disabled", "true");
    expect(fb).toHaveAccessibleDescription(/Cannot post text alone\. Facebook Reel: too long\./);
    fireEvent.click(fb);
    expect(fb).not.toBeChecked();
    // Unconnected platforms are not listed at all.
    expect(screen.queryByRole("checkbox", { name: /X/ })).toBeNull();
    fireEvent.click(li);
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    await screen.findByRole("link", { name: "Open Campaign" });
    expect(api.create).toHaveBeenCalledWith("cl", "r1", "c1", ["instagram", "linkedin"]);
  });

  it("refuses to continue without a video platform and says why", async () => {
    const { api } = setup();
    fireEvent.click(screen.getByRole("button", { name: START }));
    await screen.findByRole("heading", { name: "Make a Campaign from this clip" });
    fireEvent.click(screen.getByRole("checkbox", { name: /Instagram Reel/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /LinkedIn/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create Campaign" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/at least one platform that takes the video/);
    expect(api.create).not.toHaveBeenCalled();
  });
});
