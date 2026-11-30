import { describe, it, expect, vi, afterEach } from "vitest";
import { APIError, campaignMediaApi } from "@/lib/api";

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("campaignMediaApi.upload", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("throws the nested detail.error.message from a 400 with its status", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(400, {
          detail: {
            error: {
              code: "INVALID_IMAGE_TYPE",
              message: "Only .png, .jpg, .jpeg, and .webp files are supported.",
              detail: {},
            },
          },
        }),
      ),
    );
    const file = new File(["x"], "x.gif", { type: "image/gif" });

    const err = await campaignMediaApi.upload("camp-1", file).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).message).toBe("Only .png, .jpg, .jpeg, and .webp files are supported.");
    expect((err as APIError).code).toBe("INVALID_IMAGE_TYPE");
    expect((err as APIError).status).toBe(400);
  });

  it("wraps a network failure as a NETWORK_ERROR APIError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const file = new File(["x"], "x.png", { type: "image/png" });

    const err = await campaignMediaApi.upload("camp-1", file).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).code).toBe("NETWORK_ERROR");
  });

  it("returns the created media item on 201", async () => {
    const item = { id: "m1", url: "https://cdn/x.png", alt: null, media_type: "image", position: 0, created_at: "" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(201, item)));
    const file = new File(["x"], "x.png", { type: "image/png" });
    await expect(campaignMediaApi.upload("camp-1", file)).resolves.toEqual(item);
  });
});
