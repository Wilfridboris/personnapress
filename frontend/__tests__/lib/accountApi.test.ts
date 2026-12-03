import { describe, it, expect, vi, afterEach } from "vitest";
import { accountApi, APIError } from "@/lib/api";

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

function blobResponse(blob: Blob, contentType = "application/json", blobImpl?: () => Promise<Blob>) {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ "content-type": contentType }),
    blob: blobImpl ?? (async () => blob),
  } as unknown as Response;
}

describe("accountApi", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("GETs /account/me with the cookie", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { email: "a@b.com", has_password: true }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(accountApi.getMe()).resolves.toEqual({ email: "a@b.com", has_password: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/account\/me$/);
    expect(init.method ?? "GET").toBe("GET");
    expect(init.credentials).toBe("include");
  });

  it("POSTs /account/delete with the email and password", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { redirect_url: "/login?deleted=1" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(accountApi.deleteAccount("a@b.com", "secret")).resolves.toEqual({
      redirect_url: "/login?deleted=1",
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/account\/delete$/);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ email: "a@b.com", password: "secret" });
  });

  it("sends password: null for an account without a password", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { redirect_url: "/login?deleted=1" }));
    vi.stubGlobal("fetch", fetchMock);

    await accountApi.deleteAccount("a@b.com", null);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ email: "a@b.com", password: null });
  });
  it("GETs /account/export with the cookie and returns the blob", async () => {
    const blob = new Blob(['{"format_version":1}'], { type: "application/json" });
    const fetchMock = vi.fn().mockResolvedValue(blobResponse(blob));
    vi.stubGlobal("fetch", fetchMock);

    await expect(accountApi.exportData()).resolves.toBe(blob);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/account\/export$/);
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
  });

  it("throws the server error on a 429", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(429, { error: { code: "RATE_LIMIT_EXCEEDED", message: "Too many requests", detail: {} } })
    );
    vi.stubGlobal("fetch", fetchMock);

    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).status).toBe(429);
    expect((err as APIError).code).toBe("RATE_LIMIT_EXCEEDED");
  });

  it("throws the export failure message on a 5xx without a JSON body", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError("not json");
      },
    } as unknown as Response);
    vi.stubGlobal("fetch", fetchMock);

    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).status).toBe(502);
    expect((err as APIError).message).toBe("We could not prepare your export. Try again.");
  });

  it("throws a network error when the request fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).code).toBe("NETWORK_ERROR");
  });
  it("keeps the 401 status of an expired session", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(401, { detail: { error: { code: "INVALID_TOKEN", message: "Session expired.", detail: {} } } })
      )
    );
    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).status).toBe(401);
    expect((err as APIError).code).toBe("INVALID_TOKEN");
  });

  it("refuses a 2xx response that is not JSON", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(blobResponse(new Blob(["<html>"]), "text/html")));
    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).code).toBe("UNEXPECTED_CONTENT_TYPE");
    expect((err as APIError).message).toBe("We could not prepare your export. Try again.");
  });

  it("accepts a JSON content type with a charset", async () => {
    const blob = new Blob(["{}"]);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(blobResponse(blob, "application/json; charset=utf-8")));
    await expect(accountApi.exportData()).resolves.toBe(blob);
  });

  it("throws the network error shape when reading the body fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        blobResponse(new Blob([]), "application/json", async () => {
          throw new TypeError("network error");
        })
      )
    );
    const err = await accountApi.exportData().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect((err as APIError).code).toBe("NETWORK_ERROR");
    expect((err as APIError).message).toBe("We could not prepare your export. Try again.");
  });
});
