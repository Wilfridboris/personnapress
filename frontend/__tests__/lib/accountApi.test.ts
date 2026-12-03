import { describe, it, expect, vi, afterEach } from "vitest";
import { accountApi } from "@/lib/api";

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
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
});
