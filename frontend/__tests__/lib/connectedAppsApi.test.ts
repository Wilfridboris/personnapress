// @vitest-environment node
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { disconnectFailure } from "@/lib/aiAgents";
import { connectedAppsApi } from "@/lib/api";
// The other half: backend/tests/mcp/test_sign_in_rules.py.
import contract from "../../../shared/fixtures/oauth-routes.json";

const API = "http://localhost:8000/api/v1";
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
  expect(init?.credentials).toBe("include");
  expect(init?.signal).toBeInstanceOf(AbortSignal);
  return [init?.method ?? "GET", String(url)];
};

it("lists with the session cookie", async () => {
  fetchMock.mockResolvedValue(Response.json({ items: [] }));
  expect(await connectedAppsApi.list()).toEqual({ items: [] });
  const [method, path] = contract.connected_apps;
  expect(sent()).toEqual([method, API + path]);
});

it("disconnects, and reads the empty 204 answer as done", async () => {
  fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
  await expect(connectedAppsApi.disconnect("c1")).resolves.toBeUndefined();
  const [method, path] = contract.disconnect;
  expect(sent()).toEqual([method, API + path.replace("{connection_id}", "c1")]);
});

it("passes the server's code on", async () => {
  fetchMock.mockResolvedValue(Response.json({ detail: { error: { code: "APP_NOT_FOUND", message: "x" } } }, { status: 404 }));
  expect(disconnectFailure(await connectedAppsApi.disconnect("c1").catch((e: unknown) => e))).toBe("other_account");
});
