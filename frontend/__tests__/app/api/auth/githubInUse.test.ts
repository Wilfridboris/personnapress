/** Back from GitHub's install page while GitHub's sign-in is off: what the API's answer becomes. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const CLIENT = "0b0e8c1e-6d0f-4a53-9d5e-0d5f6c1f2a3b";
const STATE = "ab".repeat(32);
const fetchMock = vi.fn();

beforeEach(() => {
  vi.resetModules();
  process.env.GITHUB_APP_SLUG = "pp";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

async function callback(status: number, body: unknown = {}) {
  fetchMock.mockResolvedValueOnce(json(body, status));
  const { GET } = await import("@/app/api/auth/github/callback/route");
  const request = new NextRequest(`http://localhost:3000/api/auth/github/callback?installation_id=123&state=${STATE}`);
  request.cookies.set(`github_oauth_state_${STATE.slice(0, 16)}`, JSON.stringify({ state: STATE, clientId: CLIENT }));
  return new URL((await GET(request)).headers.get("location") ?? "");
}

const refusal = (code: string, message: string) => ({ detail: { error: { code, message } } });

describe("GitHub callback with an installation", () => {
  it.each([
    [null, "github"],
    ["acme/blog", "github-kept"],
  ])("connects it, repository %s", async (account_identifier, success) => {
    const location = await callback(201, { platform: "github_pages", connected: true, account_identifier });
    expect(location.pathname).toBe(`/clients/${CLIENT}/connections`);
    expect(location.searchParams.get("success")).toBe(success);
    expect(location.searchParams.get("github")).toBe("connected");
    // The person picked this account on GitHub.
    expect(JSON.parse(String(fetchMock.mock.calls[0][1].body))).toEqual({ installation_id: "123", replace: true });
  });

  it.each([
    ["GITHUB_INSTALLATION_NOT_ACCEPTED", "not_accepted"],
    ["GITHUB_INSTALLATION_GONE", "gone"],
  ])("says what to do after %s, in our own words", async (code, notice) => {
    expect((await callback(403, refusal(code, "What to do."))).search).toBe(`?github=${notice}`);
  });

  it.each([
    [400, {}], [403, refusal("FORBIDDEN", "Internal words.")], [409, refusal("OTHER", "Internal words.")], [429, {}],
  ])("shows no other text of the API (%i)", async (status, body) => {
    expect((await callback(status, body)).search).toBe("?github=failed");
  });

  it("starts the sign-in when the API asks for proof", async () => {
    fetchMock.mockResolvedValueOnce(json(refusal("GITHUB_PROOF_REQUIRED", "Sign in."), 403));
    fetchMock.mockResolvedValueOnce(json({ authorize_url: "https://github.com/login/oauth/authorize?x=1" }));
    const { GET } = await import("@/app/api/auth/github/callback/route");
    const request = new NextRequest(`http://localhost:3000/api/auth/github/callback?installation_id=123&state=${STATE}`);
    request.cookies.set(`github_oauth_state_${STATE.slice(0, 16)}`, JSON.stringify({ state: STATE, clientId: CLIENT }));
    expect((await GET(request)).headers.get("location")).toBe("https://github.com/login/oauth/authorize?x=1");
  });
});
