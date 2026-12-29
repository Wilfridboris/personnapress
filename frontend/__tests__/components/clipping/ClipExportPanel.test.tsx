/** Story 31.9: the export panel with a fake worker, API and upload. */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Clip } from "@/lib/clipping/clipsApi";
import { abortedError } from "@/lib/clipping/engine";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { ClipExportApi } from "@/lib/clipping/export/exportApi";
import { CLOUD_UNAVAILABLE_REASON } from "@/lib/clipping/export/target";
import {
  ClipExportPanel,
  EXPORT_DISCARDED,
  EXPORT_NEEDS_FILE,
  statusLine,
} from "@/components/clipping/export/ClipExportPanel";

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    status: "accepted",
    title: "My clip",
    start_seconds: 0,
    end_seconds: 30,
    keep_segments: null,
    crop: null,
    captions: null,
    export_state: null,
    export_stale: false,
    export: null,
    ...over,
  } as unknown as Clip;
}

const RENDER = {
  blob: new Blob(["x"], { type: "video/mp4" }),
  byteSize: 1,
  width: 1080,
  height: 1920,
  frames: 900,
  durationSeconds: 30,
  encoder: "hardware",
  elapsedSeconds: 10,
  realtimeFactor: 3,
};

const FITS = [
  { platform: "instagram", post_format: "reel", label: "Instagram Reel", fits: true, messages: [], blocker: null },
  { platform: "x", post_format: "video", label: "X video", fits: false, messages: ["The video is too long for X."], blocker: null },
];

function makeApi(over: Partial<ClipExportApi> = {}): ClipExportApi {
  return {
    get: vi.fn(async () => ({ clip: clip(), fits: FITS })),
    start: vi.fn(async () => ({
      export_id: "e1",
      clip: clip({ export_state: "exporting" }),
      upload: { endpoint: "u", bucket: "b", object_name: "o", token: "t", content_type: "video/mp4", chunk_size: 6, expires_at: "", api_key: null },
    })),
    confirm: vi.fn(async () => ({ clip: clip({ export_state: "exported", export: { id: "e1", url: "https://s/x.mp4" } }), fits: FITS })),
    fail: vi.fn(async () => clip({ export_state: "failed" })),
    cancel: vi.fn(async () => clip()),
    ...over,
  };
}

function worker(render = RENDER) {
  return {
    run: vi.fn(async (op: string, _p: unknown, opts: { onProgress?: (f: number) => void }) => {
      if (op === "export-clip") {
        for (const f of [0.01, 0.02, 0.05, 0.11, 0.5, 1]) opts.onProgress?.(f);
        return render;
      }
      return { container: "mp4", duration: 30, width: 1080, height: 1920 };
    }),
  };
}

const caps: ClippingCapabilities = {
  webCodecs: true,
  worker: true,
  offscreenCanvas: true,
  mobile: false,
  videoDecode: true,
  audioDecode: true,
  videoEncode: { "1080p": { supported: true, hardware: true }, "720p": { supported: true, hardware: true } },
  audioEncode: true,
  hardwareEncoder: true,
};

function QueryWrapper({ children }: { children: React.ReactNode }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function setup(props: Partial<Parameters<typeof ClipExportPanel>[0]> = {}) {
  const onClipChange = vi.fn();
  const api = props.api ?? makeApi();
  const w = worker();
  const utils = render(
    <ClipExportPanel
      clientId="cl"
      recordingId="r1"
      clip={clip()}
      file={new File(["src"], "talk.mp4")}
      words={[]}
      segments={[]}
      onClipChange={onClipChange}
      support={decideClippingSupport(caps)}
      api={api}
      loadWorker={async () => w as never}
      upload={vi.fn(async () => undefined)}
      createObjectUrl={() => "blob:fake"}
      revokeObjectUrl={vi.fn()}
      {...props}
    />,
    { wrapper: QueryWrapper },
  );
  return { ...utils, onClipChange, api, w };
}

beforeEach(() => {
  try {
    window.localStorage.clear();
  } catch {
    /* ignore */
  }
});
afterEach(() => vi.restoreAllMocks());

describe("ClipExportPanel", () => {
  it("offers Local and a disabled Cloud with its reason", () => {
    setup();
    expect(screen.getByRole("radio", { name: /On this computer/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /In the cloud/ })).toBeDisabled();
    expect(screen.getByText(CLOUD_UNAVAILABLE_REASON)).toBeInTheDocument();
  });

  it("shows one line and keeps Export disabled when this computer cannot export", () => {
    const { container } = setup({ support: decideClippingSupport({ ...caps, audioEncode: false }) });
    expect(screen.getByRole("radio", { name: /On this computer/ })).toBeDisabled();
    expect(screen.getByRole("radio", { name: /In the cloud/ })).toBeDisabled();
    expect(
      screen.getByText(
        "This computer cannot create AAC audio in the browser. Export this clip from a current desktop version of Chrome or Edge on another computer.",
      ),
    ).toBeInTheDocument();
    const exportButton = screen.getByRole("button", { name: "Export" });
    expect(exportButton).toHaveAttribute("aria-disabled", "true");
    expect(exportButton).toHaveAccessibleDescription("This computer cannot export this clip.");
    // The only mention of the cloud is the disabled radio and its reason.
    const cloudRadio = screen.getByRole("radio", { name: /In the cloud/ }).closest("div");
    const rest = Array.from(container.querySelectorAll("p, span, h3, legend, button")).filter(
      (el) => !cloudRadio?.contains(el),
    );
    for (const el of rest) expect(el.textContent ?? "").not.toMatch(/cloud/i);
  });

  it("exports, shows the fit list and offers a download", async () => {
    const { api, onClipChange } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    await screen.findByText("Export finished.");
    expect(api.start).toHaveBeenCalled();
    expect(api.confirm).toHaveBeenCalledWith("cl", "r1", "c1", "e1");
    expect(onClipChange).toHaveBeenCalledWith(expect.objectContaining({ export_state: "exported" }));
    expect(screen.getByRole("link", { name: /Download/ })).toHaveAttribute("href", "blob:fake");
  });

  it("status line moves in 10 percent steps", () => {
    expect(statusLine("exporting", 7)).toBe("Exporting 0%");
    expect(statusLine("exporting", 19)).toBe("Exporting 10%");
    expect(statusLine("uploading", 100)).toBe("Uploading 100%");
  });

  it("shows the keep-open note and warns on unload while exporting, and cancels", async () => {
    let release: (() => void) | null = null;
    const w = {
      run: vi.fn(
        (op: string, _p: unknown, opts: { signal?: AbortSignal }) =>
          new Promise((resolve, reject) => {
            opts.signal?.addEventListener("abort", () => reject(abortedError()));
            release = () => resolve(RENDER);
          }),
      ),
    };
    const { api } = setup({ loadWorker: async () => w as never });
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    await screen.findByText("Keep this tab open until the export finishes.");
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
    fireEvent.click(screen.getByRole("button", { name: /Cancel export/ }));
    await waitFor(() => expect(screen.queryByText("Keep this tab open until the export finishes.")).not.toBeInTheDocument());
    expect(api.start).not.toHaveBeenCalled();
    expect(release).not.toBeNull();
  });

  it("offers 720p after a slow software export", async () => {
    const slow = worker({ ...RENDER, encoder: "software", realtimeFactor: 0.6 });
    setup({ loadWorker: async () => slow as never });
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    await screen.findByRole("button", { name: "Export at 720p" });
  });

  it("shows a failure with Retry", async () => {
    const api = makeApi({ confirm: vi.fn(async () => { throw new Error("boom"); }) });
    setup({ api });
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The export did not finish. Try again.");
    expect(screen.getByRole("button", { name: /Retry/ })).toBeEnabled();
    expect(api.fail).toHaveBeenCalled();
  });

  it("on reload shows the exported state with the public URL, fits and the stale notice", async () => {
    setup({ clip: clip({ export_state: "exported", export_stale: true, export: { id: "e1", url: "https://s/x.mp4" } }) });
    expect(screen.getByRole("link", { name: /Download/ })).toHaveAttribute("href", "https://s/x.mp4?download=My+clip.mp4");
    expect(screen.getByText(/changed after it was exported/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Re-export/ })).toBeEnabled();
    await screen.findByText(/Instagram Reel/);
    expect(screen.getByText(/too long for X/)).toBeInTheDocument();
  });

  it("is read-only for a discarded clip, and says why under Export", () => {
    const { api } = setup({ clip: clip({ status: "discarded" }) });
    const exportButton = screen.getByRole("button", { name: "Export" });
    expect(exportButton).toHaveAttribute("aria-disabled", "true");
    expect(exportButton).toHaveAccessibleDescription(EXPORT_DISCARDED);
    fireEvent.click(exportButton);
    expect(api.start).not.toHaveBeenCalled();
  });

  it("without the recording file, Export points at the file banner (s41)", () => {
    const { api } = setup({ file: null });
    const exportButton = screen.getByRole("button", { name: "Export" });
    expect(exportButton).toHaveAccessibleDescription(EXPORT_NEEDS_FILE);
    fireEvent.click(exportButton);
    expect(api.start).not.toHaveBeenCalled();
  });

  it("can cancel an export left unfinished in another session", async () => {
    const { api, onClipChange } = setup({ clip: clip({ export_state: "exporting", export: { id: "old" } }) });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Cancel the unfinished export" }));
    });
    expect(api.cancel).toHaveBeenCalledWith("cl", "r1", "c1", "old");
    expect(onClipChange).toHaveBeenCalled();
  });

  it("remembers the chosen quality", () => {
    setup();
    fireEvent.change(screen.getByLabelText("Quality"), { target: { value: "720p" } });
    expect(window.localStorage.getItem("personnapress.clipExport.preference")).toContain("720p");
  });
});

describe("ClipExportPanel review fixes", () => {
  it("makes a safe file name and a download URL for a stored export", async () => {
    const { downloadName, publicDownloadUrl } = await import("@/lib/videoDownload");
    expect(downloadName('A/B: "c"?')).toBe("A B c .mp4".replace(" .mp4", ".mp4"));
    expect(downloadName("")).toBe("clip.mp4");
    expect(publicDownloadUrl("https://s/x.mp4", "a b.mp4")).toBe("https://s/x.mp4?download=a+b.mp4");
  });

  it("takes the default from a capability decision that arrives after mount", () => {
    const software = decideClippingSupport({
      ...caps,
      videoEncode: { "1080p": { supported: true, hardware: false }, "720p": { supported: true, hardware: false } },
      hardwareEncoder: false,
    });
    const { rerender } = setup({ support: null });
    expect(screen.getByLabelText("Quality")).toHaveValue("1080p");
    rerender(
      <ClipExportPanel
        clientId="cl"
        recordingId="r1"
        clip={clip()}
        file={new File(["src"], "talk.mp4")}
        words={[]}
        segments={[]}
        onClipChange={vi.fn()}
        support={software}
        api={makeApi()}
        loadWorker={async () => worker() as never}
      />,
    );
    expect(screen.getByLabelText("Quality")).toHaveValue("720p");
    expect(screen.getByText(/no hardware video encoder/)).toBeInTheDocument();
  });

  it("shows a plain message when the worker cannot load", async () => {
    setup({ loadWorker: async () => { throw new Error("TypeError: internal x"); } });
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The export did not finish. Try again.");
  });
});

describe("Export status badge (s41)", () => {
  it("reads Exporting, Exported or Export failed, and nothing before a first export", async () => {
    const first = setup();
    expect(screen.queryByText("Exported")).toBeNull();
    expect(screen.getByRole("button", { name: "Export" }).className).toMatch(/shadow-brutal/);
    first.unmount();
    const second = setup({ clip: clip({ export_state: "exported", export: { id: "e1", url: "https://s/x.mp4" } }) });
    expect(screen.getByText("Exported")).toBeInTheDocument();
    // Once exported, exporting again is not the step's main action.
    expect(screen.getByRole("button", { name: "Export again" }).className).not.toMatch(/shadow-brutal/);
    second.unmount();
    setup({ clip: clip({ export_state: "failed", export: { id: "e1", error_message: "It stopped." } }) });
    expect(screen.getByText("Export failed")).toBeInTheDocument();
  });

  it("reads Exporting during a run in this tab, and Export failed after a failed run", async () => {
    let fail: (e: Error) => void = () => {};
    const api = makeApi({ start: vi.fn(() => new Promise((_, reject) => (fail = reject))) as never });
    setup({ api });
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByText("Exporting")).toBeInTheDocument();
    await act(async () => fail(new Error("offline")));
    expect(await screen.findByText("Export failed")).toBeInTheDocument();
  });

  it("gives the discarded reason to the disabled choices too", () => {
    setup({ clip: clip({ status: "discarded" }) });
    expect(screen.getByRole("radio", { name: /On this computer/ })).toHaveAccessibleDescription(
      expect.stringContaining(EXPORT_DISCARDED),
    );
    expect(screen.getByLabelText("Quality")).toHaveAccessibleDescription(EXPORT_DISCARDED);
  });

  it("offers Download as a button-styled link to the stored export", () => {
    setup({ clip: clip({ export_state: "exported", export: { id: "e1", url: "https://s/x.mp4" } }) });
    const link = screen.getByRole("link", { name: "Download" });
    expect(link).toHaveAttribute("download", "My clip.mp4");
    expect(link.className).toMatch(/min-h-11/);
  });

  it("says that the export was deleted after its video was posted, and can be made again (Story 36-9)", () => {
    const line = "This export was deleted after its video was posted. You can export the clip again.";
    const gone = setup({ clip: clip({ export_state: null, export: { removed_at: "2027-01-09T17:00:00Z" } }) });
    expect(screen.getByText(line)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
    expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
    gone.unmount();
    setup();
    expect(screen.queryByText(line)).toBeNull();
  });

  it("no longer holds the Campaign action (it moved to the Post step)", () => {
    setup({ clip: clip({ export_state: "exported", export: { id: "e1", url: "https://s/x.mp4" } }) });
    expect(screen.queryByRole("button", { name: /Campaign/ })).toBeNull();
  });
});
