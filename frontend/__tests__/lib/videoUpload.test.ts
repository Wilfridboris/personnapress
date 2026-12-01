import { describe, it, expect, vi } from "vitest";
import { tusMetadata, uploadVideoResumable, VideoUploadError } from "@/lib/videoUpload";
import type { VideoUploadTicket } from "@/lib/types";

const ticket: VideoUploadTicket = {
  endpoint: "https://proj.supabase.co/storage/v1/upload/resumable/sign",
  bucket: "campaign-videos",
  object_name: "camp/item.mp4",
  token: "signed-token",
  content_type: "video/mp4",
  chunk_size: 4,
  expires_at: "2026-12-01T00:00:00Z",
  api_key: null,
};

function response(status: number, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : "", { status, headers });
}

describe("tusMetadata", () => {
  it("encodes the server-chosen bucket and object in base64", () => {
    const meta = tusMetadata(ticket);
    expect(meta).toContain(`bucketName ${btoa("campaign-videos")}`);
    expect(meta).toContain(`objectName ${btoa("camp/item.mp4")}`);
    expect(meta).toContain(`contentType ${btoa("video/mp4")}`);
  });
});

describe("uploadVideoResumable", () => {
  it("creates the upload then sends fixed chunks with the signature", async () => {
    const calls: { method: string; headers: Record<string, string> }[] = [];
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const headers = init?.headers as Record<string, string>;
      calls.push({ method: init?.method ?? "GET", headers });
      if (init?.method === "POST") return response(201, { Location: "/storage/v1/upload/resumable/sign/abc" });
      const offset = Number(headers["Upload-Offset"]);
      const size = (init?.body as Blob).size;
      return response(204, { "Upload-Offset": String(offset + size) });
    });
    const progress: number[] = [];
    await uploadVideoResumable(new Blob(["0123456789"]), ticket, {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      onProgress: (p) => progress.push(p.sent),
    });
    expect(calls.map((c) => c.method)).toEqual(["POST", "PATCH", "PATCH", "PATCH"]);
    expect(calls[0].headers["Upload-Length"]).toBe("10");
    expect(calls.every((c) => c.headers["x-signature"] === "signed-token")).toBe(true);
    expect(progress).toEqual([0, 4, 8, 10]);
    expect(String(fetchImpl.mock.calls[1][0])).toBe("https://proj.supabase.co/storage/v1/upload/resumable/sign/abc");
  });

  it("resumes from the server offset after a dropped connection", async () => {
    let dropped = false;
    const methods: string[] = [];
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      methods.push(method);
      const headers = init?.headers as Record<string, string>;
      if (method === "POST") return response(201, { Location: "https://x/upload/1" });
      if (method === "HEAD") return response(200, { "Upload-Offset": "4" });
      if (!dropped && headers["Upload-Offset"] === "4") {
        dropped = true;
        throw new TypeError("network");
      }
      return response(204, { "Upload-Offset": String(Number(headers["Upload-Offset"]) + (init?.body as Blob).size) });
    });
    const retries: number[] = [];
    await uploadVideoResumable(new Blob(["01234567"]), ticket, {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      wait: async () => undefined,
      onProgress: (p) => retries.push(p.retry),
    });
    expect(methods).toEqual(["POST", "PATCH", "PATCH", "HEAD", "PATCH"]);
    expect(retries).toContain(1);
  });

  it("gives up after a bounded number of attempts", async () => {
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return response(201, { Location: "https://x/upload/1" });
      if (init?.method === "HEAD") return response(200, { "Upload-Offset": "0" });
      return response(503);
    });
    await expect(
      uploadVideoResumable(new Blob(["0123"]), ticket, {
        fetchImpl: fetchImpl as unknown as typeof fetch,
        wait: async () => undefined,
      }),
    ).rejects.toThrow(/could not continue/);
  });

  it("reports a cancel as cancelled", async () => {
    const controller = new AbortController();
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return response(201, { Location: "https://x/upload/1" });
      controller.abort();
      throw new DOMException("aborted", "AbortError");
    });
    const err = await uploadVideoResumable(new Blob(["0123"]), ticket, {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: controller.signal,
    }).catch((e) => e);
    expect(err).toBeInstanceOf(VideoUploadError);
    expect((err as VideoUploadError).cancelled).toBe(true);
  });

  it("explains a refused create plainly", async () => {
    const fetchImpl = vi.fn(async () => response(413));
    await expect(
      uploadVideoResumable(new Blob(["0123"]), ticket, { fetchImpl: fetchImpl as unknown as typeof fetch }),
    ).rejects.toThrow("This video is larger than storage accepts. Choose a smaller file.");
  });

  it("retries a transient create failure", async () => {
    let creates = 0;
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        creates += 1;
        if (creates === 1) return response(503);
        return response(201, { Location: "https://x/upload/1" });
      }
      const headers = init?.headers as Record<string, string>;
      return response(204, { "Upload-Offset": String(Number(headers["Upload-Offset"]) + (init?.body as Blob).size) });
    });
    await uploadVideoResumable(new Blob(["0123"]), ticket, {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      wait: async () => undefined,
    });
    expect(creates).toBe(2);
  });

  it("says the link expired on a 403", async () => {
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return response(201, { Location: "https://x/upload/1" });
      return response(403);
    });
    await expect(
      uploadVideoResumable(new Blob(["0123"]), ticket, { fetchImpl: fetchImpl as unknown as typeof fetch }),
    ).rejects.toThrow("The upload link expired. Upload the video again.");
  });

  it("cancels during the retry wait and terminates the upload", async () => {
    const controller = new AbortController();
    const methods: string[] = [];
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      methods.push(init?.method ?? "GET");
      if (init?.method === "POST") return response(201, { Location: "https://x/upload/1" });
      if (init?.method === "DELETE") return response(204);
      return response(503);
    });
    const err = await uploadVideoResumable(new Blob(["0123"]), ticket, {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: controller.signal,
      wait: () => {
        controller.abort();
        return new Promise(() => undefined);
      },
    }).catch((e) => e);
    expect((err as VideoUploadError).cancelled).toBe(true);
    expect(methods).toEqual(["POST", "PATCH", "DELETE"]);
  });

  it('says the link expired when the resume check finds the upload gone (Epic 29 retro FN-9)', async () => {
    for (const status of [404, 410]) {
      const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
        if (init?.method === 'POST') return response(201, { Location: 'https://x/upload/1' });
        if (init?.method === 'HEAD') return response(status);
        return response(500);
      });
      await expect(
        uploadVideoResumable(new Blob(['0123']), ticket, {
          fetchImpl: fetchImpl as unknown as typeof fetch,
          wait: async () => undefined,
        }),
      ).rejects.toThrow('The upload link expired. Upload the video again.');
    }
  });
});
