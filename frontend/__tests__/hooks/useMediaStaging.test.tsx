import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { APIError } from "@/lib/api";

const api = vi.hoisted(() => ({
  uploadImage: vi.fn(),
  startVideoUpload: vi.fn(),
  confirmVideo: vi.fn(),
  remove: vi.fn(),
  plan: vi.fn(),
  create: vi.fn(),
}));
vi.mock("@/lib/mediaStagingApi", () => ({ mediaStagingApi: api, CANCELLED_CODE: "UPLOAD_CANCELLED" }));

const uploadVideoResumable = vi.hoisted(() => vi.fn());
vi.mock("@/lib/videoUpload", async (orig) => ({
  ...(await orig<typeof import("@/lib/videoUpload")>()),
  uploadVideoResumable,
}));

import {
  IMAGE_TOO_LARGE,
  TOO_MANY_IMAGES,
  TOO_MANY_VIDEOS,
  UNSUPPORTED_FILE,
  useMediaStaging,
} from "@/hooks/useMediaStaging";
import { readStagedItems, stagingStorageKey, writeStagedItems } from "@/lib/mediaStagingSession";

const LATER = new Date(Date.now() + 23 * 3600_000).toISOString();

function file(name: string, type: string, size = 1000): File {
  const f = new File(["x"], name, { type });
  Object.defineProperty(f, "size", { value: size });
  return f;
}

function imageResult(n: number) {
  return { token: `img-${n}`, kind: "image", url: `https://cdn/${n}.jpg`, name: `${n}.jpg`, staged_id: `s${n}`, expires_at: LATER };
}

const ticket = { endpoint: "https://store/upload", bucket: "b", object_name: "o", content_type: "video/mp4", token: "t", chunk_size: 10, api_key: null };

beforeEach(() => {
  sessionStorage.clear();
  Object.values(api).forEach((fn) => fn.mockReset());
  uploadVideoResumable.mockReset();
  api.remove.mockResolvedValue(undefined);
});

describe("useMediaStaging", () => {
  it("uploads an image with progress, then keeps its token in sessionStorage", async () => {
    let resolve!: (v: unknown) => void;
    api.uploadImage.mockImplementation((_c: string, _f: File, opts: { onProgress: (a: number, b: number) => void }) => {
      opts.onProgress(50, 100);
      return new Promise((r) => (resolve = r));
    });
    const announce = vi.fn();
    const { result } = renderHook(() => useMediaStaging("c1", { announce }));
    act(() => result.current.addFiles([file("1.jpg", "image/jpeg")]));
    expect(result.current.items[0]).toMatchObject({ state: "uploading", progress: 50 });
    expect(result.current.canContinue).toBe(false);
    expect(result.current.busy).toBe(true);
    await act(async () => resolve(imageResult(1)));
    expect(result.current.items[0]).toMatchObject({ state: "ready", token: "img-1", previewUrl: "https://cdn/1.jpg" });
    expect(result.current.readyTokens).toEqual(["img-1"]);
    expect(result.current.canContinue).toBe(true);
    expect(readStagedItems("c1").items.map((i) => i.token)).toEqual(["img-1"]);
    expect(announce).toHaveBeenCalledWith("1.jpg uploaded.");
  });

  it("refuses unsupported and oversize files before any upload, without Retry", () => {
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() =>
      result.current.addFiles([file("notes.pdf", "application/pdf"), file("big.png", "image/png", 6 * 1024 * 1024)]),
    );
    expect(api.uploadImage).not.toHaveBeenCalled();
    expect(result.current.items.map((i) => [i.state, i.error, i.retryable])).toEqual([
      ["failed", UNSUPPORTED_FILE, false],
      ["failed", IMAGE_TOO_LARGE, false],
    ]);
  });

  it("caps a batch at 20 images and 5 videos before upload", () => {
    api.uploadImage.mockReturnValue(new Promise(() => undefined));
    api.startVideoUpload.mockReturnValue(new Promise(() => undefined));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles(Array.from({ length: 21 }, (_, i) => file(`${i}.jpg`, "image/jpeg"))));
    act(() => result.current.addFiles(Array.from({ length: 6 }, (_, i) => file(`${i}.mp4`, "video/mp4"))));
    expect(api.uploadImage).toHaveBeenCalledTimes(20);
    expect(api.startVideoUpload).toHaveBeenCalledTimes(5);
    expect(result.current.items.filter((i) => i.state === "failed").map((i) => i.error)).toEqual([
      TOO_MANY_IMAGES,
      TOO_MANY_VIDEOS,
    ]);
  });

  it("uploads a video, shows it processing while confirmed, then ready with its facts", async () => {
    api.startVideoUpload.mockResolvedValue({ staged_id: "v1", upload: ticket, upload_token: "up-1", expires_at: LATER });
    uploadVideoResumable.mockImplementation(async (_f: File, _t: unknown, opts: { onProgress: (p: unknown) => void }) => {
      opts.onProgress({ sent: 5, total: 10, retry: 0 });
    });
    let confirmDone!: (v: unknown) => void;
    api.confirmVideo.mockReturnValue(new Promise((r) => (confirmDone = r)));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles([file("clip.mov", "")]));
    await waitFor(() => expect(result.current.items[0].state).toBe("processing"));
    expect(api.startVideoUpload).toHaveBeenCalledWith("c1", { name: "clip.mov", type: "video/quicktime", size: 1000 });
    expect(api.confirmVideo).toHaveBeenCalledWith("c1", "v1", "up-1");
    // Continue may go on while the video is checked; it survives a reload.
    expect(result.current.canContinue).toBe(true);
    expect(result.current.readyTokens).toEqual([]);
    expect(readStagedItems("c1").items[0]).toMatchObject({ status: "processing", uploadToken: "up-1" });
    await act(async () =>
      confirmDone({ token: "vid-1", kind: "video", status: "ready", name: "clip.mov", staged_id: "v1", duration_seconds: 20, width: 1080, height: 1920, expires_at: LATER }),
    );
    expect(result.current.items[0]).toMatchObject({ state: "ready", token: "vid-1", durationSeconds: 20, height: 1920 });
    expect(result.current.readyTokens).toEqual(["vid-1"]);
  });

  it("offers Retry after a 503 on confirm, which only asks again", async () => {
    api.startVideoUpload.mockResolvedValue({ staged_id: "v1", upload: ticket, upload_token: "up-1", expires_at: LATER });
    uploadVideoResumable.mockResolvedValue(undefined);
    api.confirmVideo.mockRejectedValueOnce(new APIError("Storage is busy. Try again.", "STORAGE_UNAVAILABLE", 503));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles([file("clip.mp4", "video/mp4")]));
    await waitFor(() => expect(result.current.items[0].state).toBe("failed"));
    expect(result.current.items[0]).toMatchObject({ error: "Storage is busy. Try again.", retryable: true });
    api.confirmVideo.mockResolvedValueOnce({ token: "vid-1", kind: "video", status: "ready", name: "clip.mp4", staged_id: "v1", duration_seconds: 9, width: 1, height: 1, expires_at: LATER });
    await act(async () => result.current.retry(result.current.items[0].key));
    expect(api.startVideoUpload).toHaveBeenCalledTimes(1);
    expect(result.current.items[0].state).toBe("ready");
  });

  it("shows the reason of a refused video (422) with no Retry", async () => {
    api.startVideoUpload.mockResolvedValue({ staged_id: "v1", upload: ticket, upload_token: "up-1", expires_at: LATER });
    uploadVideoResumable.mockResolvedValue(undefined);
    api.confirmVideo.mockRejectedValue(new APIError("This file is not a playable MP4 or MOV video.", "VIDEO_UNREADABLE", 422));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles([file("clip.mp4", "video/mp4")]));
    await waitFor(() => expect(result.current.items[0].state).toBe("failed"));
    expect(result.current.items[0]).toMatchObject({ error: "This file is not a playable MP4 or MOV video.", retryable: false });
  });

  it("retries a failed network image upload with the same file", async () => {
    api.uploadImage.mockRejectedValueOnce(new APIError("The upload stopped. Check your connection and try again.", "NETWORK_ERROR", 0));
    api.uploadImage.mockResolvedValueOnce(imageResult(1));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles([file("1.jpg", "image/jpeg")]));
    await waitFor(() => expect(result.current.items[0].state).toBe("failed"));
    expect(result.current.items[0].retryable).toBe(true);
    await act(async () => result.current.retry(result.current.items[0].key));
    expect(api.uploadImage).toHaveBeenCalledTimes(2);
    expect(result.current.items[0].state).toBe("ready");
  });

  it("removes a file and deletes its staged copy", async () => {
    api.uploadImage.mockResolvedValue(imageResult(1));
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.addFiles([file("1.jpg", "image/jpeg")]));
    await waitFor(() => expect(result.current.items[0].state).toBe("ready"));
    act(() => result.current.remove(result.current.items[0].key));
    expect(result.current.items).toEqual([]);
    expect(api.remove).toHaveBeenCalledWith("c1", "img-1");
    expect(sessionStorage.getItem(stagingStorageKey("c1"))).toBeNull();
  });

  it("restores the batch after a reload and drops expired files with the reason", () => {
    writeStagedItems("c1", [
      { key: "a", kind: "image", name: "a.jpg", status: "ready", token: "img-a", uploadToken: null, stagedId: "sa", previewUrl: "https://cdn/a.jpg", expiresAt: LATER, durationSeconds: null, width: null, height: null },
      { key: "b", kind: "video", name: "old.mp4", status: "ready", token: "vid-b", uploadToken: null, stagedId: "sb", previewUrl: null, expiresAt: "2020-01-01T00:00:00Z", durationSeconds: 5, width: 1, height: 1 },
    ]);
    const { result } = renderHook(() => useMediaStaging("c1"));
    expect(result.current.readyTokens).toEqual(["img-a"]);
    expect(result.current.expired).toEqual(["old.mp4"]);
    act(() => result.current.dismissExpired());
    expect(result.current.expired).toEqual([]);
  });

  it("asks again for a restored video that was still being checked", async () => {
    writeStagedItems("c1", [
      { key: "v", kind: "video", name: "clip.mp4", status: "processing", token: null, uploadToken: "up-1", stagedId: "v1", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
    ]);
    api.confirmVideo.mockResolvedValue({ token: "vid-1", kind: "video", status: "ready", name: "clip.mp4", staged_id: "v1", duration_seconds: 20, width: 1, height: 1, expires_at: LATER });
    const { result } = renderHook(() => useMediaStaging("c1"));
    await waitFor(() => expect(result.current.items[0].state).toBe("ready"));
    expect(api.confirmVideo).toHaveBeenCalledWith("c1", "v1", "up-1");
  });

  it("drops exactly the tokens the server listed, and ignores tokens that match nothing", () => {
    writeStagedItems("c1", [
      { key: "a", kind: "image", name: "a.jpg", status: "ready", token: "img-a", uploadToken: null, stagedId: "sa", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
      { key: "b", kind: "image", name: "b.jpg", status: "ready", token: "img-b", uploadToken: null, stagedId: "sb", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
      { key: "c", kind: "image", name: "c.jpg", status: "ready", token: "img-c", uploadToken: null, stagedId: "sc", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
    ]);
    const announce = vi.fn();
    const { result } = renderHook(() => useMediaStaging("c1", { announce }));
    expect(result.current.readyCount).toBe(3);
    act(() => result.current.markExpired(["img-a", "img-c"]));
    expect(result.current.readyTokens).toEqual(["img-b"]);
    expect(result.current.readyCount).toBe(1);
    expect(result.current.expired).toEqual(["a.jpg", "c.jpg"]);
    announce.mockClear();
    act(() => result.current.markExpired(["unknown-token"]));
    act(() => result.current.markExpired([]));
    expect(result.current.readyTokens).toEqual(["img-b"]);
    expect(result.current.expired).toEqual(["a.jpg", "c.jpg"]);
    expect(announce).not.toHaveBeenCalled();
  });

  it("drops files past their expiry time when called with no tokens", () => {
    writeStagedItems("c1", [
      { key: "a", kind: "image", name: "a.jpg", status: "ready", token: "img-a", uploadToken: null, stagedId: "sa", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
    ]);
    const { result } = renderHook(() => useMediaStaging("c1"));
    vi.useFakeTimers({ now: Date.now() + 24 * 3600_000, toFake: ["Date"] });
    try {
      act(() => result.current.markExpired());
    } finally {
      vi.useRealTimers();
    }
    expect(result.current.readyTokens).toEqual([]);
    expect(result.current.expired).toEqual(["a.jpg"]);
  });

  it("warns before leaving only while something is uploading", async () => {
    const add = vi.spyOn(window, "addEventListener");
    const removeListener = vi.spyOn(window, "removeEventListener");
    let resolve!: (v: unknown) => void;
    api.uploadImage.mockReturnValue(new Promise((r) => (resolve = r)));
    const { result } = renderHook(() => useMediaStaging("c1"));
    const unloadAdds = () => add.mock.calls.filter(([type]) => type === "beforeunload");
    expect(unloadAdds()).toHaveLength(0);
    act(() => result.current.addFiles([file("1.jpg", "image/jpeg")]));
    expect(unloadAdds()).toHaveLength(1);
    const handler = unloadAdds()[0][1] as (e: Event) => void;
    const event = new Event("beforeunload", { cancelable: true });
    handler(event);
    expect(event.defaultPrevented).toBe(true);
    await act(async () => resolve(imageResult(1)));
    expect(result.current.busy).toBe(false);
    expect(removeListener).toHaveBeenCalledWith("beforeunload", handler);
    add.mockRestore();
    removeListener.mockRestore();
  });

  it("drops files the server called expired, and clears the batch", () => {
    writeStagedItems("c1", [
      { key: "a", kind: "image", name: "a.jpg", status: "ready", token: "img-a", uploadToken: null, stagedId: "sa", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
      { key: "b", kind: "image", name: "b.jpg", status: "ready", token: "img-b", uploadToken: null, stagedId: "sb", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
    ]);
    const { result } = renderHook(() => useMediaStaging("c1"));
    act(() => result.current.markExpired(["img-a"]));
    expect(result.current.readyTokens).toEqual(["img-b"]);
    expect(result.current.expired).toEqual(["a.jpg"]);
    act(() => result.current.clear());
    expect(result.current.items).toEqual([]);
    expect(sessionStorage.getItem(stagingStorageKey("c1"))).toBeNull();
  });
});
