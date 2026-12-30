/**
 * Connecting a YouTube channel (Story 32-4): the API builds the Google address
 * and the callback decides what the Connections page still has to ask or say.
 * The returns shared with the other platforms are in returnToOrigin,
 * mediaReturn and connectionStateLost.
 */
import { createHash } from "crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET as start } from "@/app/api/auth/youtube/route";
import { GET as callback } from "@/app/api/auth/youtube/callback/route";

const CLIENT = "11111111-2222-4333-8444-555555555555";
const CAMPAIGN = "22222222-3333-4444-8555-666666666666";
const APP = "http://localhost:3000";
const PAGE = `${APP}/clients/${CLIENT}/connections`;
const API = `http://localhost:8000/api/v1/clients/${CLIENT}/connections/youtube`;
const VERIFIER = "v".repeat(43);

const fetchMock = vi.fn();
const answer = (body: unknown, status = 200) => fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status }));

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const startRequest = (query = `client_id=${CLIENT}`) =>
  new NextRequest(`${APP}/api/auth/youtube?${query}`, { headers: { cookie: "session=s-token; other=1" } });

function callbackRequest(query: string, fields: Record<string, unknown> = {}) {
  const cookie = encodeURIComponent(JSON.stringify({ state: "s1", clientId: CLIENT, codeVerifier: VERIFIER, ...fields }));
  return new NextRequest(`${APP}/api/auth/youtube/callback?${query}`, {
    headers: { cookie: `session=s-token; oauth_state_youtube=${cookie}` },
  });
}

/** The message a redirect carries to the Connections page. */
const errorOf = (res: Response) => new URL(res.headers.get("location")!).searchParams.get("error");

describe("start", () => {
  it("sends the browser to the address the API built, with the state and proof kept in an httpOnly cookie", async () => {
    answer({ authorize_url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" });
    const res = await start(startRequest());
    expect(res.headers.get("location")).toBe("https://accounts.google.com/o/oauth2/v2/auth?x=1");

    const setCookie = res.headers.get("set-cookie")!;
    expect(setCookie).toMatch(/HttpOnly/i);
    expect(setCookie).toMatch(/SameSite=lax/i);
    expect(setCookie).toMatch(/Max-Age=600/i);
    const cookie = JSON.parse(decodeURIComponent(setCookie.match(/oauth_state_youtube=([^;]+)/)![1]));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${API}/start`);
    // Only the session goes along, and the verifier stays here: the API gets its hash.
    expect(init.headers.Cookie).toBe("session=s-token");
    expect(JSON.parse(init.body)).toEqual({
      state: cookie.state,
      code_challenge: createHash("sha256").update(cookie.codeVerifier).digest("base64url"),
    });
    expect(cookie.state).toMatch(/^[0-9a-f]{64}$/);
    expect(cookie.codeVerifier).toHaveLength(43);
  });

  it.each([
    ["no keys on the server", () => answer({ authorize_url: null }), "Connecting YouTube is not available yet."],
    ["a refusal", () => answer({ detail: "x" }, 401), "YouTube connection failed. Try again."],
    ["the API away", () => fetchMock.mockRejectedValue(new Error("down")), "YouTube connection failed. Try again."],
  ])("lands on Connections with a message: %s", async (_case, given, message) => {
    given();
    const res = await start(startRequest(`client_id=${CLIENT}&return_to=media`));
    expect(res.headers.get("location")!.startsWith(`${PAGE}?`)).toBe(true);
    expect(res.headers.get("location")).toContain("&return_to=media");
    expect(errorOf(res)).toBe(message);
    expect(res.headers.get("set-cookie")).toBeNull();
  });

  it("is not part of onboarding, and wants a real client id", async () => {
    answer({ authorize_url: "https://accounts.google.com/x" });
    const res = await start(startRequest(`client_id=${CLIENT}&return_to=onboarding`));
    expect(decodeURIComponent(res.headers.get("set-cookie")!)).not.toContain("onboarding");
    fetchMock.mockClear();
    expect((await start(startRequest("client_id=../x"))).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("callback", () => {
  it("gives the API the code and the proof, and clears the cookie", async () => {
    answer({ can_upload: true, ask_made_for_kids: false, channel_changed: false }, 201);
    const res = await callback(callbackRequest("code=c1&state=s1"));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${API}/callback`);
    expect(init.headers.Cookie).toBe("session=s-token");
    expect(JSON.parse(init.body)).toEqual({ code: "c1", code_verifier: VERIFIER });
    expect(res.headers.get("location")).toBe(`${PAGE}?success=youtube`);
    expect(res.headers.get("set-cookie")).toMatch(/oauth_state_youtube=;/);
  });

  const ask = { can_upload: true, ask_made_for_kids: true, channel_changed: false };
  it.each([
    ["asks about a new channel", ask, {}, `${PAGE}?youtube_setup=1`],
    ["says it is another channel", { ...ask, channel_changed: true }, {}, `${PAGE}?youtube_setup=changed`],
    ["asks nothing while uploads are not allowed", { ...ask, can_upload: false }, {}, `${PAGE}?youtube_setup=no_upload`],
    [
      "says both: no uploads, and another channel",
      { can_upload: false, ask_made_for_kids: false, channel_changed: true },
      {},
      `${PAGE}?youtube_setup=no_upload_changed`,
    ],
    ["keeps the media return", ask, { returnTo: "media" }, `${PAGE}?youtube_setup=1&return_to=media`],
    [
      "keeps the Campaign return",
      ask,
      { returnTo: "campaign", campaignId: CAMPAIGN },
      `${PAGE}?youtube_setup=1&return_to=campaign&campaign_id=${CAMPAIGN}`,
    ],
    [
      "stays on the Connections tab",
      ask,
      { returnTo: "connections" },
      `${APP}/clients/${CLIENT}?tab=connections&youtube_setup=1`,
    ],
  ])("%s", async (_case, body, fields, location) => {
    answer(body, 201);
    const res = await callback(callbackRequest("code=c1&state=s1", fields));
    expect(res.headers.get("location")).toBe(location);
  });

  it.each([
    ["error=access_denied&state=s1", "YouTube was not connected, because the request was cancelled at Google."],
    ["error=admin_policy_enforced&state=s1", "Google refused the connection: admin policy enforced. Try connecting again."],
    ["state=s1", "Google did not finish the sign-in. Try connecting again."],
  ])("says what Google answered: %s", async (query, message) => {
    const res = await callback(callbackRequest(query));
    expect(errorOf(res)).toBe(message);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["<html>", "", "null", '"ok"'])("never calls it connected on an answer it cannot read: %j", async (body) => {
    fetchMock.mockResolvedValue(new Response(body, { status: 201 }));
    const res = await callback(callbackRequest("code=c1&state=s1"));
    expect(errorOf(res)).toBe("YouTube connection failed. Try again.");
    expect(res.headers.get("location")).not.toContain("success");
  });

  it("shows the API's own YouTube sentences and nothing else of it", async () => {
    answer({ detail: { error: { code: "YOUTUBE_NO_CHANNEL", message: "This Google account has no YouTube channel." } } }, 422);
    expect(errorOf(await callback(callbackRequest("code=c1&state=s1")))).toBe("This Google account has no YouTube channel.");
    for (const body of [{ detail: { error: { code: "INTERNAL", message: "Traceback" } } }, { detail: "Not authenticated" }, []]) {
      answer(body, 500);
      expect(errorOf(await callback(callbackRequest("code=c1&state=s1")))).toBe("YouTube connection failed. Try again.");
    }
    fetchMock.mockRejectedValue(new Error("down"));
    expect(errorOf(await callback(callbackRequest("code=c1&state=s1")))).toBe("YouTube connection failed. Try again.");
  });
});
