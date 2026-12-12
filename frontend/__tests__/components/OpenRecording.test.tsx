import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { OpenRecording, stageLine } from "@/components/clipping/OpenRecording";
import type { ExtractedAudio } from "@/lib/clipping/audioExtract";
import { ClippingError } from "@/lib/clipping/engine";
import type { MediaRunner } from "@/lib/clipping/openRecording";
import type { ProbeResult } from "@/lib/clipping/probe";
import type { FileHandleStore } from "@/lib/clipping/fileHandles";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";

const BANNED = /[—–]|--|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;

const PROBE: ProbeResult = {
  fileName: "talk.mp4", byteSize: 4, container: "mp4", mimeType: null, duration: 60, width: 1920,
  height: 1080, rotation: 0, frameRate: 30, videoCodec: "avc", videoDecodable: true, hasAudio: true,
  audioCodec: "aac", audioDecodable: true, audioSampleRate: 48000, audioChannels: 2,
};

const AUDIO: ExtractedAudio = {
  format: "opus-webm", mimeType: "audio/webm", sampleRate: 16000, boundaries: "silence-aware", totalSamples: 16000,
  parts: [{ index: 0, startSample: 0, sampleCount: 16000, startSeconds: 0, durationSeconds: 1, byteSize: 3, blob: new Blob(["abc"]) }],
};

function rec(status: SourceRecording["status"]): SourceRecording {
  return {
    id: "r1", client_id: "c1", file_name: "talk.mp4", byte_size: 4, duration_seconds: 60, width: 1920, height: 1080,
    frame_rate: 30, container: "mp4", video_codec: "avc", audio_codec: "aac", has_audio: true,
    fingerprint: "v1:4:" + "a".repeat(64), status, failure_reason: null, audio_format: null, audio_sample_rate: null,
    audio_part_count: null, audio_parts: [], audio_ready_at: null, audio_deleted_at: null, created_at: "", updated_at: "",
  };
}

function api(overrides: Partial<RecordingsApi> = {}): RecordingsApi {
  return {
    getLimits: vi.fn(async () => ({
      max_recording_seconds: 14400, max_audio_part_bytes: 20_000_000, max_audio_parts: 64,
      max_audio_part_seconds: 900, sample_rate: 16000,
    })),
    list: vi.fn(),
    match: vi.fn(async () => ({ recording: null, same_name: [] })),
    create: vi.fn(async () => rec("created")),
    get: vi.fn(),
    issueUploadTargets: vi.fn(async () => ({
      recording: rec("audio_uploading"),
      targets: [{ index: 0, upload_url: "signed-0", content_type: "audio/webm" }],
    })),
    confirmPart: vi.fn(async () => rec("audio_uploading")),
    completeAudio: vi.fn(async () => rec("audio_ready")),
    abandonAudio: vi.fn(async () => rec("failed")),
    remove: vi.fn(),
    ...overrides,
  } as RecordingsApi;
}

function runner(probe = PROBE, extract?: (signal?: AbortSignal) => Promise<ExtractedAudio>): MediaRunner {
  return {
    run: vi.fn(async (op: string, _p: unknown, o?: { signal?: AbortSignal; onProgress?: (f: number) => void }) => {
      if (op === "probe") return probe;
      o?.onProgress?.(0.4);
      return extract ? extract(o?.signal) : AUDIO;
    }),
  } as unknown as MediaRunner;
}

const fingerprint = async () => "v1:4:" + "a".repeat(64);
const file = () => new File(["abcd"], "talk.mp4", { type: "video/mp4" });

function setup(props: Partial<Parameters<typeof OpenRecording>[0]> = {}) {
  const onOpened = vi.fn();
  const utils = render(
    <OpenRecording
      clientId="c1"
      api={api()}
      createRunner={async () => runner()}
      fingerprint={fingerprint}
      put={async () => {}}
      onOpened={onOpened}
      usageApi={{ usage: vi.fn(() => Promise.reject(new Error("offline"))) }}
      {...props}
    />,
  );
  const input = utils.container.querySelector("input[type=file]") as HTMLInputElement;
  return { ...utils, input, onOpened };
}

describe("OpenRecording plan allowance (Story 31.11)", () => {
  const usage = {
    plan: "starter", plan_label: "Starter plan", month: "2026-12-01", resets_on: "2027-01-01",
    max_recording_seconds: 7200, near_limit_share: 0.8,
    transcription: { limit_seconds: 18000, used_seconds: 15000, reserved_seconds: 0, remaining_seconds: 3000 },
    suggestions: { limit_runs: 10, used_runs: 1, remaining_runs: 9 },
    clients: [], upgrade_url: "/account#choose-plan",
  };

  it("shows what is left before a file is chosen", async () => {
    setup({ usageApi: { usage: vi.fn(async () => usage) } });
    expect(await screen.findByTestId("clipping-allowance")).toHaveTextContent(
      "50 minutes of transcription left this month, until 1 January 2027. Recordings can be up to 2 hours long on your plan.",
    );
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("explains a lapsed plan with a link, and reads the allowance again after opening", async () => {
    const lapsed = {
      ...usage,
      plan: "lapsed",
      transcription: { limit_seconds: 0, used_seconds: 0, reserved_seconds: 0, remaining_seconds: 0 },
    };
    const read = vi.fn(async () => lapsed);
    const { input, onOpened } = setup({ usageApi: { usage: read } });
    const line = await screen.findByTestId("clipping-allowance");
    expect(line).toHaveTextContent("Your subscription is not active");
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
    await userEvent.upload(input, file());
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  });

  it("says nothing about the allowance when it cannot be read", async () => {
    setup();
    await waitFor(() => expect(screen.queryByTestId("clipping-allowance")).toBeNull());
  });

  it("shows the server's usage warning after opening, with a See plans link", async () => {
    const warning = "This recording is 1 hour long, and your Starter plan has 50 minutes of transcription left this month.";
    const a = api({ create: vi.fn(async () => ({ ...rec("created"), usage_notice: warning })) });
    const { input, onOpened } = setup({ api: a });
    await userEvent.upload(input, file());
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(onOpened.mock.calls[0][0].usageNotice).toBe(warning);
    expect(screen.getByText(warning)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "See plans" });
    expect(link).toHaveAttribute("href", "/account#choose-plan");
    expect(link.className).toMatch(/min-h-11/);
  });
});

describe("OpenRecording", () => {
  it("renders a labelled region, a 44px file control, and a polite status line", () => {
    setup();
    expect(screen.getByRole("region", { name: "Open a recording" })).toBeInTheDocument();
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status.className).toMatch(/font-mono/);
    expect(screen.getByText("Choose a video file").className).toMatch(/min-h-11/);
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("opens a file end to end and reports the opened recording", async () => {
    const { input, onOpened } = setup();
    await userEvent.upload(input, file());
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(onOpened.mock.calls[0][0].recording.status).toBe("audio_ready");
    expect(screen.getByRole("status")).toHaveTextContent("The sound is ready for transcription.");
  });

  it("shows a plain message for a file without sound and creates nothing", async () => {
    const a = api();
    const { input, onOpened } = setup({ api: a, createRunner: async () => runner({ ...PROBE, hasAudio: false }) });
    await userEvent.upload(input, file());
    expect(await screen.findByRole("alert")).toHaveTextContent("This recording has no sound");
    expect(a.create).not.toHaveBeenCalled();
    expect(onOpened).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("explains a reopened recording", async () => {
    const a = api({ match: vi.fn(async () => ({ recording: rec("audio_ready"), same_name: [] })) });
    const { input } = setup({ api: a });
    await userEvent.upload(input, file());
    expect(await screen.findByText("This recording was opened before. Its sound is ready.")).toBeInTheDocument();
  });

  it("shows the mismatch notice for a same-name file with different content", async () => {
    const a = api({ match: vi.fn(async () => ({ recording: null, same_name: [rec("audio_ready")] })) });
    const { input } = setup({ api: a });
    await userEvent.upload(input, file());
    expect(await screen.findByText(/this file is different/)).toBeInTheDocument();
  });

  it("cancels: shows progress and a 44px Cancel, then abandons on the server", async () => {
    const a = api();
    const extract = (signal?: AbortSignal) =>
      new Promise<ExtractedAudio>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new ClippingError("aborted")));
      });
    const { input } = setup({ api: a, createRunner: async () => runner(PROBE, extract) });
    await userEvent.upload(input, file());
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    expect(cancel.className).toMatch(/min-h-11/);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
    expect(screen.getByRole("status")).toHaveTextContent("Preparing the sound for transcription: 40 percent.");
    await userEvent.click(cancel);
    expect(await screen.findByText("Cancelled. Nothing more was uploaded.")).toBeInTheDocument();
    expect(a.abandonAudio).toHaveBeenCalledWith("c1", "r1");
  });

  it("shows the server's plain message when the API refuses", async () => {
    const { APIError } = await import("@/lib/api");
    const a = api({
      create: vi.fn(async () => {
        throw new APIError("This client already has 500 recordings. Delete one before adding another.", "RECORDING_LIMIT", 422);
      }),
    });
    const { input } = setup({ api: a });
    await userEvent.upload(input, file());
    expect(await screen.findByRole("alert")).toHaveTextContent("already has 500 recordings");
  });

  it("has a bounded line for every stage", () => {
    for (const stage of [
      { stage: "fingerprinting" }, { stage: "probing" }, { stage: "matching" },
      { stage: "extracting", fraction: 0.5 }, { stage: "uploading", fraction: 1 }, { stage: "done" },
    ] as const) {
      const line = stageLine(stage);
      expect(line.length).toBeLessThan(80);
      expect(line).not.toMatch(BANNED);
    }
  });
});

describe("OpenRecording remembers the file where the browser can (s41)", () => {
  function store(pick: FileHandleStore["pick"], canRemember = true): FileHandleStore {
    return {
      canRemember: () => canRemember,
      get: vi.fn(async () => null),
      remember: vi.fn(async () => undefined),
      forget: vi.fn(async () => undefined),
      reopen: vi.fn(async () => ({ status: "none" as const })),
      pick: vi.fn(pick),
    };
  }

  it("picks through the handle picker and remembers the handle under the new recording", async () => {
    const handle = { name: "talk.mp4" } as FileSystemFileHandle;
    const handleStore = store(async () => ({ status: "picked", file: file(), handle }));
    const { input, onOpened } = setup({ handleStore });
    await userEvent.click(input);
    expect(handleStore.pick).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    const id = onOpened.mock.calls[0][0].recording.id;
    await waitFor(() => expect(handleStore.remember).toHaveBeenCalledWith(id, handle));
  });

  it("when the picker is not supported, asks to choose again and the next click uses the plain input", async () => {
    const handleStore = store(async () => ({ status: "unsupported" }));
    const { input, onOpened } = setup({ handleStore });
    const plainClick = vi.spyOn(HTMLInputElement.prototype, "click");
    await userEvent.click(input);
    expect(await screen.findByText("Choose the file again.")).toBeInTheDocument();
    // Never opened from code after the await.
    expect(plainClick).not.toHaveBeenCalled();
    plainClick.mockRestore();
    await userEvent.upload(input, file());
    expect(handleStore.pick).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(handleStore.remember).not.toHaveBeenCalled();
  });

  it("while a file is being opened the control stays focusable and says why it waits", async () => {
    const handleStore = store(async () => ({ status: "cancelled" }), false);
    let release: () => void = () => {};
    const { input } = setup({
      handleStore,
      fingerprint: () => new Promise<string>((r) => (release = () => r("v1:4:" + "a".repeat(64)))),
    });
    await userEvent.upload(input, file());
    expect(input).not.toBeDisabled();
    expect(input).toHaveAttribute("aria-disabled", "true");
    expect(input).toHaveAccessibleDescription("Another file can be chosen once this one is ready or cancelled.");
    release();
  });
});
