/**
 * Story 31.2: fingerprint, per-file open decision, resumable upload, and the
 * open-recording orchestration, through injected fakes (no network, no worker).
 */
import { describe, expect, it, vi } from "vitest";
import { APIError } from "@/lib/api";
import type { ExtractedAudio } from "@/lib/clipping/audioExtract";
import { HttpStatusError, planFromAudio, uploadAudioParts, type PutBlob } from "@/lib/clipping/audioUpload";
import { ClippingError } from "@/lib/clipping/engine";
import {
  FINGERPRINT_SAMPLE_BYTES,
  FINGERPRINT_SAMPLES,
  computeFileFingerprint,
  fingerprintRanges,
  isFingerprint,
} from "@/lib/clipping/fingerprint";
import { decideRecordingOpen, formatDurationLimit } from "@/lib/clipping/openDecision";
import { openErrorMessage, openRecording, type MediaRunner, type OpenStage } from "@/lib/clipping/openRecording";
import type { ProbeResult } from "@/lib/clipping/probe";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";

const LIMITS = { maxRecordingSeconds: 4 * 3600, maxAudioPartBytes: 20_000_000 };

function probe(overrides: Partial<ProbeResult> = {}): ProbeResult {
  return {
    fileName: "talk.mp4",
    byteSize: 1000,
    container: "mp4",
    mimeType: null,
    duration: 1300,
    width: 1920,
    height: 1080,
    rotation: 0,
    frameRate: 30,
    videoCodec: "avc",
    videoDecodable: true,
    hasAudio: true,
    audioCodec: "aac",
    audioDecodable: true,
    audioSampleRate: 48000,
    audioChannels: 2,
    ...overrides,
  };
}

function recording(overrides: Partial<SourceRecording> = {}): SourceRecording {
  return {
    id: "rec-1",
    client_id: "c1",
    file_name: "talk.mp4",
    byte_size: 1000,
    duration_seconds: 1300,
    width: 1920,
    height: 1080,
    frame_rate: 30,
    container: "mp4",
    video_codec: "avc",
    audio_codec: "aac",
    has_audio: true,
    fingerprint: "v1:1000:" + "a".repeat(64),
    status: "created",
    failure_reason: null,
    audio_format: null,
    audio_sample_rate: null,
    audio_part_count: null,
    audio_parts: [],
    audio_ready_at: null,
    audio_deleted_at: null,
    created_at: "",
    updated_at: "",
    ...overrides,
  };
}

function audio(sizes = [10, 20, 30]): ExtractedAudio {
  let start = 0;
  return {
    format: "opus-webm",
    mimeType: "audio/webm",
    sampleRate: 16000,
    boundaries: "silence-aware",
    totalSamples: sizes.length * 16000,
    parts: sizes.map((size, index) => {
      const part = {
        index,
        startSample: start,
        sampleCount: 16000,
        startSeconds: start / 16000,
        durationSeconds: 1,
        byteSize: size,
        blob: new Blob([new Uint8Array(size)]),
      };
      start += 16000;
      return part;
    }),
  };
}

function fakeApi(overrides: Partial<RecordingsApi> = {}): RecordingsApi {
  const targets = (indexes: number[]) =>
    indexes.map((index) => ({ index, upload_url: `signed-${index}`, content_type: "audio/webm" }));
  return {
    getLimits: vi.fn(async () => ({
      max_recording_seconds: LIMITS.maxRecordingSeconds,
      max_audio_part_bytes: LIMITS.maxAudioPartBytes,
      max_audio_parts: 64,
      max_audio_part_seconds: 900,
      sample_rate: 16000,
    })),
    list: vi.fn(async () => ({ items: [] })),
    match: vi.fn(async () => ({ recording: null, same_name: [] })),
    create: vi.fn(async () => recording()),
    get: vi.fn(async () => recording()),
    issueUploadTargets: vi.fn(async (_c, _r, plan) => ({
      recording: recording({ status: "audio_uploading" }),
      targets: targets(plan.parts.map((p: { index: number }) => p.index)),
    })),
    confirmPart: vi.fn(async () => recording({ status: "audio_uploading" })),
    completeAudio: vi.fn(async () => recording({ status: "audio_ready" })),
    abandonAudio: vi.fn(async () => recording({ status: "failed" })),
    remove: vi.fn(async () => undefined),
    ...overrides,
  };
}

const noSleep = async () => {};

// ── Fingerprint ──────────────────────────────────────────────────────────────

describe("fingerprint", () => {
  it("samples 16 ranges of 64 KiB, first and last included, on large files", () => {
    const size = 5 * 1024 ** 3;
    const ranges = fingerprintRanges(size);
    expect(ranges.length).toBe(FINGERPRINT_SAMPLES);
    expect(ranges[0]).toEqual([0, FINGERPRINT_SAMPLE_BYTES]);
    expect(ranges.at(-1)).toEqual([size - FINGERPRINT_SAMPLE_BYTES, size]);
    expect(fingerprintRanges(500)).toEqual([[0, 500]]);
    expect(fingerprintRanges(0)).toEqual([]);
  });

  it("reads at most 1 MiB and formats v1:size:sha256", async () => {
    const reads: Array<[number, number]> = [];
    const size = 3 * 1024 ** 3;
    const fakeFile = { size } as Blob;
    const fp = await computeFileFingerprint(
      fakeFile,
      async () => new Uint8Array(32).fill(171).buffer,
      async (_f, s, e) => {
        reads.push([s, e]);
        return new Uint8Array(e - s);
      },
    );
    expect(fp).toBe(`v1:${size}:${"ab".repeat(32)}`);
    expect(isFingerprint(fp)).toBe(true);
    expect(reads.reduce((n, [s, e]) => n + e - s, 0)).toBeLessThanOrEqual(1024 * 1024);
  });

  it("changes with content and with size (real SHA-256)", async () => {
    const a = await computeFileFingerprint(new Blob(["hello world"]));
    const b = await computeFileFingerprint(new Blob(["hello worle"]));
    const c = await computeFileFingerprint(new Blob(["hello world!"]));
    expect(a).not.toBe(b);
    expect(a).not.toBe(c);
    expect(a).toBe(await computeFileFingerprint(new Blob(["hello world"])));
    expect(isFingerprint("sha:1")).toBe(false);
  });
});

// ── Open decision ────────────────────────────────────────────────────────────

describe("decideRecordingOpen", () => {
  it("accepts a decodable file with sound under the limit", () => {
    expect(decideRecordingOpen(probe(), LIMITS)).toEqual({ ok: true });
  });

  it.each([
    [{ hasAudio: false }, "no_audio_track", /no sound/],
    [{ audioDecodable: false }, "cannot_decode", /sound in this file/],
    [{ videoDecodable: false }, "cannot_decode", /cannot read the video/],
    [{ duration: 0 }, "cannot_decode", /length of this recording/],
    [{ duration: 4 * 3600 + 1 }, "too_long", /4 hours limit/],
  ])("rejects %o with %s", (over, code, message) => {
    const d = decideRecordingOpen(probe(over), LIMITS);
    expect(d.ok).toBe(false);
    if (!d.ok) {
      expect(d.code).toBe(code);
      expect(d.message).toMatch(message);
      expect(d.message).not.toMatch(/[—–]|--/);
    }
  });

  it("decides per file: Opus audio opens without any AAC check", () => {
    expect(decideRecordingOpen(probe({ container: "webm", audioCodec: "opus" }), LIMITS).ok).toBe(true);
  });

  it("formats limits plainly", () => {
    expect(formatDurationLimit(3600)).toBe("1 hour");
    expect(formatDurationLimit(5400)).toBe("90 minutes");
  });
});

// ── Upload ───────────────────────────────────────────────────────────────────

describe("uploadAudioParts", () => {
  it("declares the exact plan, PUTs each part with its type, confirms, then completes", async () => {
    const api = fakeApi();
    const put = vi.fn<PutBlob>(async (_u, blob, _t, { onProgress }) => onProgress?.(blob.size));
    const progress: number[] = [];
    const result = await uploadAudioParts({
      api, clientId: "c1", recordingId: "rec-1", audio: audio(), put, onProgress: (f) => progress.push(f),
    });
    expect(api.issueUploadTargets).toHaveBeenCalledWith("c1", "rec-1", planFromAudio(audio()));
    expect(planFromAudio(audio()).parts[2]).toEqual({ index: 2, start_seconds: 2, duration_seconds: 1, byte_size: 30 });
    expect(put.mock.calls.map((c) => [c[0], c[2]])).toEqual([
      ["signed-0", "audio/webm"], ["signed-1", "audio/webm"], ["signed-2", "audio/webm"],
    ]);
    expect(api.confirmPart).toHaveBeenCalledTimes(3);
    expect(result.status).toBe("audio_ready");
    expect(progress.at(-1)).toBe(1);
    expect(progress.every((p, i) => i === 0 || p >= progress[i - 1])).toBe(true);
  });

  it("resumes: only parts the server still needs are sent", async () => {
    const api = fakeApi({
      issueUploadTargets: vi.fn(async () => ({
        recording: recording(),
        targets: [{ index: 2, upload_url: "signed-2", content_type: "audio/webm" }],
      })),
    });
    const put = vi.fn<PutBlob>(async () => {});
    await uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio(), put });
    expect(put).toHaveBeenCalledTimes(1);
    expect(put.mock.calls[0][0]).toBe("signed-2");
  });

  it("retries a failed PUT and refreshes an expired signed URL", async () => {
    const api = fakeApi();
    let calls = 0;
    const put = vi.fn<PutBlob>(async () => {
      calls += 1;
      if (calls === 1) throw new HttpStatusError(0);
      if (calls === 2) throw new HttpStatusError(403);
    });
    await uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio([5]), put, sleep: noSleep });
    expect(put).toHaveBeenCalledTimes(3);
    expect(api.issueUploadTargets).toHaveBeenCalledTimes(2);
  });

  it("gives up with upload_failed after the last attempt", async () => {
    const api = fakeApi();
    const put = vi.fn<PutBlob>(async () => {
      throw new HttpStatusError(500);
    });
    await expect(
      uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio([5]), put, sleep: noSleep, maxAttempts: 2 }),
    ).rejects.toMatchObject({ code: "upload_failed" });
    expect(api.completeAudio).not.toHaveBeenCalled();
  });

  it("stops at once on cancel", async () => {
    const api = fakeApi();
    const controller = new AbortController();
    const put = vi.fn<PutBlob>(async () => {
      controller.abort();
      throw new ClippingError("aborted");
    });
    await expect(
      uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio(), put, signal: controller.signal }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(put).toHaveBeenCalledTimes(1);
  });

  it("does not retry a plan the server refuses", async () => {
    const api = fakeApi({
      confirmPart: vi.fn(async () => {
        throw new APIError("A prepared audio part is too large to transcribe.", "AUDIO_PART_TOO_LARGE", 422);
      }),
    });
    await expect(
      uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio([5]), put: async () => {}, sleep: noSleep }),
    ).rejects.toMatchObject({ code: "upload_failed", message: "A prepared audio part is too large to transcribe." });
  });
});

// ── Orchestration ────────────────────────────────────────────────────────────

function runner(p: ProbeResult = probe(), extracted: ExtractedAudio = audio()) {
  const run = vi.fn(async (op: string, _params: unknown, options?: { onProgress?: (f: number) => void }) => {
    if (op === "probe") return p;
    options?.onProgress?.(0.5);
    return extracted;
  });
  return { run } as unknown as MediaRunner & { run: typeof run };
}

const file = new File([new Uint8Array(1000)], "talk.mp4", { type: "video/mp4" });
const fingerprint = async () => "v1:1000:" + "a".repeat(64);

describe("openRecording", () => {
  it("creates from metadata only, extracts in the worker, uploads, and reports stages", async () => {
    const api = fakeApi();
    const worker = runner();
    const stages: OpenStage[] = [];
    const result = await openRecording({
      file, clientId: "c1", worker, api, fingerprint, put: async () => {}, onStage: (s) => stages.push(s),
    });
    const payload = vi.mocked(api.create).mock.calls[0][1];
    expect(payload).toMatchObject({ file_name: "talk.mp4", byte_size: 1000, duration_seconds: 1300, has_audio: true });
    expect(Object.values(payload).some((v) => v instanceof Blob)).toBe(false);
    expect(worker.run.mock.calls.map((c) => c[0])).toEqual(["probe", "extract-audio"]);
    expect(worker.run.mock.calls[1][1]).toMatchObject({ duration: 1300, maxPartBytes: 20_000_000, maxPartSeconds: 600 });
    expect(result).toMatchObject({ reopened: false, notice: null });
    expect(result.recording.status).toBe("audio_ready");
    const order = stages.map((s) => s.stage).filter((s, i, all) => s !== all[i - 1]);
    expect(order).toEqual(["fingerprinting", "probing", "matching", "extracting", "uploading", "done"]);
  });

  it("reopens a recording whose audio is ready without extracting", async () => {
    const api = fakeApi({ match: vi.fn(async () => ({ recording: recording({ status: "audio_ready" }), same_name: [] })) });
    const worker = runner();
    const result = await openRecording({ file, clientId: "c1", worker, api, fingerprint });
    expect(result.reopened).toBe(true);
    expect(api.create).not.toHaveBeenCalled();
    expect(worker.run).toHaveBeenCalledTimes(1);
  });

  it.each(["transcribing", "transcribed", "transcription_failed"] as const)("reopens a recording that is %s without preparing the sound again", async (status) => {
    const api = fakeApi({ match: vi.fn(async () => ({ recording: recording({ status }), same_name: [] })) });
    const worker = runner();
    const result = await openRecording({ file, clientId: "c1", worker, api, fingerprint });
    expect(result.reopened).toBe(true);
    expect(api.create).not.toHaveBeenCalled();
    expect(worker.run).toHaveBeenCalledTimes(1);
  });

  it("resumes an unfinished recording found by fingerprint", async () => {
    const api = fakeApi({ match: vi.fn(async () => ({ recording: recording({ status: "audio_uploading" }), same_name: [] })) });
    const result = await openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, put: async () => {} });
    expect(api.create).not.toHaveBeenCalled();
    expect(result.reopened).toBe(true);
    expect(result.recording.status).toBe("audio_ready");
  });

  it("explains a same-name file with different content", async () => {
    const api = fakeApi({ match: vi.fn(async () => ({ recording: null, same_name: [recording({ id: "old" })] })) });
    const result = await openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, put: async () => {} });
    expect(result.notice).toMatch(/this file is different/);
    expect(api.create).toHaveBeenCalledTimes(1);
  });

  it.each([
    [{ hasAudio: false }, "no_audio_track"],
    [{ audioDecodable: false }, "cannot_decode"],
  ])("rejects %o before anything is created", async (over, code) => {
    const api = fakeApi();
    await expect(
      openRecording({ file, clientId: "c1", worker: runner(probe(over)), api, fingerprint }),
    ).rejects.toMatchObject({ code });
    expect(api.match).not.toHaveBeenCalled();
    expect(api.create).not.toHaveBeenCalled();
  });

  it("rejects a new recording over the plan maximum without creating it", async () => {
    const api = fakeApi();
    await expect(
      openRecording({ file, clientId: "c1", worker: runner(probe({ duration: 5 * 3600 })), api, fingerprint }),
    ).rejects.toMatchObject({ code: "too_long" });
    expect(api.create).not.toHaveBeenCalled();
  });

  it("reopens a recording accepted before a plan change, even over today's maximum (Story 31.11)", async () => {
    const existing = recording({ id: "old", status: "audio_ready", duration_seconds: 5 * 3600 });
    const api = fakeApi({ match: vi.fn(async () => ({ recording: existing, same_name: [] })) });
    const result = await openRecording({
      file, clientId: "c1", worker: runner(probe({ duration: 5 * 3600 })), api, fingerprint,
    });
    expect(result.reopened).toBe(true);
    expect(result.recording.id).toBe("old");
    expect(api.match).toHaveBeenCalledTimes(1);
    expect(api.create).not.toHaveBeenCalled();
  });

  it("passes the server's usage warning through from create", async () => {
    const api = fakeApi({ create: vi.fn(async () => ({ ...recording(), usage_notice: "Not enough left." })) });
    const result = await openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, put: async () => {} });
    expect(result.usageNotice).toBe("Not enough left.");
  });

  it("abandons the recording on cancel during extraction", async () => {
    const api = fakeApi();
    const controller = new AbortController();
    const worker = {
      run: vi.fn(async (op: string) => {
        if (op === "probe") return probe();
        controller.abort();
        throw new ClippingError("aborted");
      }),
    } as unknown as MediaRunner;
    await expect(
      openRecording({ file, clientId: "c1", worker, api, fingerprint, signal: controller.signal }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(api.abandonAudio).toHaveBeenCalledWith("c1", "rec-1");
  });

  it("keeps a failed upload for resuming (no abandon) and reports upload_failed", async () => {
    const api = fakeApi();
    const put: PutBlob = async () => {
      throw new HttpStatusError(500);
    };
    const err = await openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, put }).catch((e) => e);
    expect(err).toBeInstanceOf(ClippingError);
    expect(err).toMatchObject({ code: "upload_failed" });
    expect(api.abandonAudio).not.toHaveBeenCalled();
  }, 20_000);

  it("maps errors to plain messages", () => {
    expect(openErrorMessage(new APIError("Client not found.", "CLIENT_NOT_FOUND", 404))).toBe("Client not found.");
    expect(openErrorMessage(new Error("secret detail"))).not.toMatch(/secret/);
    expect(openErrorMessage(new ClippingError("too_long"))).toMatch(/longer than the current limit/);
  });
});

describe("review fixes", () => {
  it("shortens very long file names, keeping the extension", async () => {
    const { recordingFileName } = await import("@/lib/clipping/openRecording");
    const long = "a".repeat(300) + ".mp4";
    expect(recordingFileName(long).length).toBe(255);
    expect(recordingFileName(long).endsWith(".mp4")).toBe(true);
    expect(recordingFileName("  talk.mp4 ")).toBe("talk.mp4");
  });

  it("abandons the row when extraction fails (not only on cancel)", async () => {
    const api = fakeApi();
    const worker = {
      run: vi.fn(async (op: string) => {
        if (op === "probe") return probe();
        throw new ClippingError("cannot_decode");
      }),
    } as unknown as MediaRunner;
    await expect(openRecording({ file, clientId: "c1", worker, api, fingerprint })).rejects.toMatchObject({
      code: "cannot_decode",
    });
    expect(api.abandonAudio).toHaveBeenCalledWith("c1", "rec-1");
  });

  it("abandons when cancel lands right after the row is created", async () => {
    const controller = new AbortController();
    const api = fakeApi({
      create: vi.fn(async () => {
        controller.abort();
        return recording();
      }),
    });
    await expect(
      openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, signal: controller.signal }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(api.abandonAudio).toHaveBeenCalled();
  });

  it("keeps the server's message when it refuses the upload plan", async () => {
    const api = fakeApi({
      issueUploadTargets: vi.fn(async () => {
        throw new APIError("The prepared audio does not cover the whole recording.", "AUDIO_PLAN_INVALID", 422);
      }),
    });
    await expect(
      openRecording({ file, clientId: "c1", worker: runner(), api, fingerprint, put: async () => {} }),
    ).rejects.toMatchObject({ code: "upload_failed", message: "The prepared audio does not cover the whole recording." });
  });

  it("uploads parts added by a target refresh", async () => {
    let call = 0;
    const api = fakeApi({
      issueUploadTargets: vi.fn(async () => {
        call += 1;
        const indexes = call === 1 ? [1] : [0, 1];
        return {
          recording: recording(),
          targets: indexes.map((index) => ({ index, upload_url: `u${call}-${index}`, content_type: "audio/webm" })),
        };
      }),
    });
    let puts = 0;
    const put = vi.fn<PutBlob>(async () => {
      puts += 1;
      if (puts === 1) throw new HttpStatusError(403);
    });
    await uploadAudioParts({ api, clientId: "c1", recordingId: "rec-1", audio: audio([5, 6]), put, sleep: noSleep });
    expect(put.mock.calls.map((c) => c[0])).toEqual(["u1-1", "u2-1", "u2-0"]);
    expect(api.completeAudio).toHaveBeenCalled();
  });
});

describe("recordingsApi", () => {
  it("calls the backend routes with the right paths and methods", async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push([url, init]);
      return new Response(init?.method === "DELETE" ? null : "{}", { status: init?.method === "DELETE" ? 204 : 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      const { recordingsApi } = await import("@/lib/clipping/recordingsApi");
      await recordingsApi.getLimits("c 1");
      await recordingsApi.match("c1", "v1:1:" + "a".repeat(64), "my talk.mp4");
      await recordingsApi.create("c1", {} as never);
      await recordingsApi.issueUploadTargets("c1", "r1", { format: "opus-webm", sample_rate: 16000, parts: [] });
      await recordingsApi.confirmPart("c1", "r1", 3);
      await recordingsApi.completeAudio("c1", "r1");
      await recordingsApi.abandonAudio("c1", "r1");
      await recordingsApi.remove("c1", "r1");
    } finally {
      vi.unstubAllGlobals();
    }
    const seen = calls.map(([url, init]) => `${init?.method ?? "GET"} ${url.replace(/^.*\/api\/v1/, "")}`);
    expect(seen).toEqual([
      "GET /clients/c%201/recordings/limits",
      `GET /clients/c1/recordings/match?fingerprint=v1%3A1%3A${"a".repeat(64)}&file_name=my+talk.mp4`,
      "POST /clients/c1/recordings",
      "POST /clients/c1/recordings/r1/audio/upload-targets",
      "POST /clients/c1/recordings/r1/audio/parts/3/confirm",
      "POST /clients/c1/recordings/r1/audio/complete",
      "POST /clients/c1/recordings/r1/audio/abandon",
      "DELETE /clients/c1/recordings/r1",
    ]);
    expect(calls.every(([, init]) => init?.credentials === "include")).toBe(true);
  });
});

describe("xhrPutBlob", () => {
  class FakeXhr {
    static last: FakeXhr;
    status = 0;
    timeout = 0;
    headers: Record<string, string> = {};
    method = "";
    url = "";
    upload: { onprogress: ((e: { loaded: number }) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    ontimeout: (() => void) | null = null;
    constructor() {
      FakeXhr.last = this;
    }
    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }
    setRequestHeader(k: string, v: string) {
      this.headers[k] = v;
    }
    send() {}
    abort() {
      this.onabort?.();
    }
  }

  async function run(drive: (x: FakeXhr) => void, signal?: AbortSignal) {
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    try {
      const { xhrPutBlob } = await import("@/lib/clipping/audioUpload");
      const progress: number[] = [];
      const p = xhrPutBlob("signed-url", new Blob(["abc"]), "audio/webm", { signal, onProgress: (n) => progress.push(n) });
      drive(FakeXhr.last);
      const result = await p.then(() => "ok", (e: unknown) => e);
      return { result, progress, xhr: FakeXhr.last };
    } finally {
      vi.unstubAllGlobals();
    }
  }

  it("PUTs with the content type, a timeout, and progress; resolves on 2xx", async () => {
    const { result, progress, xhr } = await run((x) => {
      x.upload.onprogress?.({ loaded: 2 });
      x.status = 200;
      x.onload?.();
    });
    expect(result).toBe("ok");
    expect(xhr.method).toBe("PUT");
    expect(xhr.headers["Content-Type"]).toBe("audio/webm");
    expect(xhr.timeout).toBeGreaterThan(0);
    expect(progress).toEqual([2]);
  });

  it("rejects non-2xx with the status, network errors and timeouts with 0, and maps abort", async () => {
    const forbidden = await run((x) => {
      x.status = 403;
      x.onload?.();
    });
    expect(forbidden.result).toMatchObject({ status: 403 });
    expect((await run((x) => x.onerror?.())).result).toMatchObject({ status: 0 });
    expect((await run((x) => x.ontimeout?.())).result).toMatchObject({ status: 0 });
    const controller = new AbortController();
    const aborted = await run(() => controller.abort(), controller.signal);
    expect(aborted.result).toMatchObject({ code: "aborted" });
  });
});
