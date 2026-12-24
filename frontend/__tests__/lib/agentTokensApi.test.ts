// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createTokenFailure } from "@/lib/aiAgents";
import { agentTokensApi } from "@/lib/api";

const URL_BASE = "http://localhost:8000/api/v1/account/agent-tokens";
const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const sent = () => {
  const [url, init] = fetchMock.mock.calls[0];
  return { url, method: init?.method ?? "GET", body: init?.body && JSON.parse(String(init.body)), credentials: init?.credentials };
};

describe("agentTokensApi", () => {
  it("lists with the session cookie", async () => {
    fetchMock.mockResolvedValue(Response.json({ items: [] }));
    expect(await agentTokensApi.list()).toEqual({ items: [] });
    expect(sent()).toEqual({ url: URL_BASE, method: "GET", body: undefined, credentials: "include" });
  });

  it("creates with exactly the fields the server knows", async () => {
    fetchMock.mockResolvedValue(Response.json({ id: "t", token: "ppa_x" }, { status: 201 }));
    const created = await agentTokensApi.create({ name: "Cursor", scope: "full", expires_in_days: null });
    expect(created.token).toBe("ppa_x");
    expect(sent()).toEqual({
      url: URL_BASE,
      method: "POST",
      body: { name: "Cursor", scope: "full", expires_in_days: null },
      credentials: "include",
    });
  });

  it("revokes, and reads the empty 204 answer as done", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(agentTokensApi.revoke("t1")).resolves.toBeUndefined();
    expect(sent()).toEqual({ url: `${URL_BASE}/t1`, method: "DELETE", body: undefined, credentials: "include" });
  });

  it("passes the server's code and status on", async () => {
    fetchMock.mockResolvedValue(Response.json({ detail: { error: { code: "TOKEN_NOT_FOUND", message: "x" } } }, { status: 404 }));
    await expect(agentTokensApi.revoke("t1")).rejects.toMatchObject({ code: "TOKEN_NOT_FOUND", status: 404 });
  });

  it("gives up on a create after 30 seconds, and then the token may exist", async () => {
    const limit = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(limit.signal);
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal!.reason));
        }),
    );
    const pending = agentTokensApi.create({ name: "Cursor", scope: "draft", expires_in_days: 90 });
    expect(timeout).toHaveBeenCalledExactlyOnceWith(30_000);
    limit.abort(new DOMException("The operation timed out.", "TimeoutError"));
    const err = await pending.catch((e: unknown) => e);
    expect(createTokenFailure(err)).toBe("no_response");
  });
});
