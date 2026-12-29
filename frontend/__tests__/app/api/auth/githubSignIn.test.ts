/** Connecting GitHub through its sign-in: start, return, and the page's request for the outcome. */
import { createHash } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const CLIENT = "0b0e8c1e-6d0f-4a53-9d5e-0d5f6c1f2a3b";
const APP = "http://localhost:3000";
const fetchMock = vi.fn();

beforeEach(() => {
  vi.resetModules();
  process.env.APP_URL = APP;
  process.env.BACKEND_URL = "http://localhost:8000";
  process.env.GITHUB_APP_SLUG = "pp";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const cookieHeader = (cookies: Record<string, unknown>) =>
  Object.entries(cookies)
    .map(([k, v]) => `${k}=${encodeURIComponent(typeof v === "string" ? v : JSON.stringify(v))}`)
    .join("; ");

function setCookie(res: Response, name: string) {
  const raw = res.headers.getSetCookie().find((c) => c.startsWith(`${name}=`)) ?? "";
  const value = decodeURIComponent(raw.slice(name.length + 1).split(";")[0]);
  return { raw, value: value ? (JSON.parse(value) as Record<string, unknown>) : null };
}

const sentBody = (call = 0) => JSON.parse(String(fetchMock.mock.calls[call][1].body)) as Record<string, unknown>;

/** The one state cookie an answer sets, with the flow in its name. */
function newState(res: Response) {
  const names = res.headers
    .getSetCookie()
    .filter((c) => c.startsWith("github_oauth_state_") && !/Max-Age=0/i.test(c))
    .map((c) => c.split("=")[0]);
  expect(names).toHaveLength(1);
  const { raw, value } = setCookie(res, names[0]);
  expect(names[0]).toBe(`github_oauth_state_${String(value!.state).slice(0, 16)}`);
  return { raw, value: value! };
}

const isCleared = (res: Response, name: string) => /Max-Age=0/i.test(setCookie(res, name).raw);
const AUTHORIZE = "https://github.com/login/oauth/authorize?x=1";
const NOTICE = `${APP}/clients?error=connection_not_finished`;

async function start(query: string, authorizeUrl: string | null = AUTHORIZE, headers: Record<string, string> = {}) {
  fetchMock.mockResolvedValue(json({ authorize_url: authorizeUrl }));
  const { GET } = await import("@/app/api/auth/github/route");
  return GET(new NextRequest(`${APP}/api/auth/github?${query}`, { headers: { cookie: "session=s1", ...headers } }));
}

describe("start", () => {
  it("sends the person to GitHub's sign-in with state and PKCE", async () => {
    // What only the callback knows cannot be claimed in the address.
    const res = await start(`client_id=${CLIENT}&choose=1&after_install=1&installation_id=42`);
    expect(res.headers.get("location")).toBe(AUTHORIZE);
    expect(fetchMock.mock.calls[0][0]).toBe(`http://localhost:8000/api/v1/clients/${CLIENT}/connections/github/start`);
    expect(fetchMock.mock.calls[0][1].headers.Cookie).toBe("session=s1");
    const { raw, value } = newState(res);
    expect(raw).toMatch(/HttpOnly/i);
    expect(value).toEqual({ state: value.state, codeVerifier: value.codeVerifier, clientId: CLIENT, signIn: true, choose: true });
    expect(sentBody()).toEqual({
      state: value.state,
      code_challenge: createHash("sha256").update(String(value.codeVerifier)).digest("base64url"),
      choose: true,
    });
  });

  it("goes to the install page while the sign-in is off, as before", async () => {
    const res = await start(`client_id=${CLIENT}`, null);
    const { value } = newState(res);
    expect(res.headers.get("location")).toBe(`https://github.com/apps/pp/installations/new?state=${value.state}`);
    expect(value).toEqual({ state: value.state, clientId: CLIENT });
  });

  it("goes to the install page on request, and remembers that a sign-in follows", async () => {
    const res = await start(`client_id=${CLIENT}&install=1`);
    expect(res.headers.get("location")).toContain("https://github.com/apps/pp/installations/new?state=");
    const { value } = newState(res);
    expect(value).toEqual({ state: value.state, clientId: CLIENT, signIn: true });
  });

  it("never falls back to the install page when the API does not answer", async () => {
    fetchMock.mockResolvedValue(json({}, 500));
    const { GET } = await import("@/app/api/auth/github/route");
    const res = await GET(new NextRequest(`${APP}/api/auth/github?client_id=${CLIENT}`));
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=failed`);
  });

  it("refuses a client id that is not one", async () => {
    expect((await start("client_id=../x")).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["cross-site", "same-site", "none"])("does not start from a link that is %s", async (site) => {
    const res = await start(`client_id=${CLIENT}`, AUTHORIZE, { "sec-fetch-site": site });
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=other_site`);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(res.headers.getSetCookie()).toEqual([]);
  });

  it("keeps the number of an account just added, only when the person will choose", async () => {
    expect(newState(await start(`client_id=${CLIENT}&choose=1&installation=42`)).value).toMatchObject({ choose: true, installationId: "42" });
    for (const query of ["installation=42", "choose=1&installation=4x2"]) {
      expect(newState(await start(`client_id=${CLIENT}&${query}`)).value).not.toHaveProperty("installationId");
    }
    // Nor does the API hear of it before the person has signed in.
    expect(JSON.stringify(fetchMock.mock.calls)).not.toContain("installation");
  });

  it("starts from our own page", async () => {
    const res = await start(`client_id=${CLIENT}`, AUTHORIZE, { "sec-fetch-site": "same-origin" });
    expect(res.headers.get("location")).toBe(AUTHORIZE);
  });
});

const STATE = "ab".repeat(32);
const FLOW = STATE.slice(0, 16);
const STATE_COOKIE = `github_oauth_state_${FLOW}`;
const CODE_COOKIE = `github_oauth_code_${FLOW}`;
const signingIn = { state: STATE, clientId: CLIENT, signIn: true, codeVerifier: "v" };
const installing = { state: STATE, clientId: CLIENT, signIn: true };

async function comeBack(query: string, cookie: unknown = signingIn, others: Record<string, unknown> = {}) {
  const { GET } = await import("@/app/api/auth/github/callback/route");
  return GET(new NextRequest(`${APP}/api/auth/github/callback?${query}`, {
    // GitHub sends the browser here, so to a start route this would be cross-site.
    headers: { cookie: cookieHeader({ ...(cookie ? { [STATE_COOKIE]: cookie } : {}), ...others }), "sec-fetch-site": "cross-site" },
  }));
}

describe("return from the sign-in", () => {
  it("hands the code to the page in a cookie no script can read", async () => {
    const res = await comeBack(`code=abc&state=${STATE}`);
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=${FLOW}`);
    const { raw, value } = setCookie(res, CODE_COOKIE);
    expect(raw).toMatch(/HttpOnly/i);
    expect(raw).toContain("Path=/api/auth/github");
    expect(value).toMatchObject({ code: "abc", codeVerifier: "v", clientId: CLIENT });
    expect(isCleared(res, STATE_COOKIE)).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["code=abc", `code=abc&state=${"cd".repeat(32)}`, "code=abc&state=short", `error=access_denied&state=${"cd".repeat(32)}`])(
    "refuses %s and leaves the sign-in of another tab alone",
    async (query) => {
      const res = await comeBack(query);
      expect(res.headers.get("location")).toBe(NOTICE);
      expect(res.headers.getSetCookie().join()).not.toContain(FLOW);
    },
  );

  it("says a cancelled sign-in was not completed", async () => {
    const res = await comeBack(`error=access_denied&error_description=Injected&state=${STATE}`);
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=cancelled`);
  });

  it.each([
    ["redirect_uri_mismatch", "redirect_uri_mismatch"],
    ["Injected words", "unknown error"],
  ])("does not blame the person for %s, and logs its checked name", async (error, logged) => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const res = await comeBack(`error=${encodeURIComponent(error)}&state=${STATE}`);
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=unavailable`);
    expect(warn).toHaveBeenCalledWith("GitHub refused a sign-in:", logged);
    warn.mockRestore();
  });
});

describe("return from the install page with the sign-in on", () => {
  it.each(["", "code=x&"])("signs in again itself, without trusting the number (%s)", async (extra) => {
    fetchMock.mockResolvedValue(json({ authorize_url: AUTHORIZE }));
    const res = await comeBack(`${extra}installation_id=42&setup_action=install&state=${STATE}`, installing);
    expect(res.headers.get("location")).toBe(AUTHORIZE);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/connections\/github\/start$/);
    expect(newState(res).value).toMatchObject({ clientId: CLIENT, afterInstall: true, installationId: "42", signIn: true });
    expect(isCleared(res, STATE_COOKIE)).toBe(true);
  });

  it("does not go back to the install page when the sign-in was switched off meanwhile", async () => {
    fetchMock.mockResolvedValue(json({ authorize_url: null }));
    const res = await comeBack(`installation_id=42&setup_action=install&state=${STATE}`, installing);
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=not_started`);
    expect(isCleared(res, STATE_COOKIE)).toBe(true);
  });
});

describe("return after a change on GitHub, which has no state", () => {
  const update = "installation_id=42&setup_action=update";
  const off = { state: STATE, clientId: CLIENT };
  const second = "ef".repeat(32);

  it("signs in again, once, while the sign-in is on", async () => {
    fetchMock.mockResolvedValue(json({ authorize_url: AUTHORIZE }));
    const res = await comeBack(update, installing);
    expect(res.headers.get("location")).toBe(AUTHORIZE);
    expect(isCleared(res, STATE_COOKIE)).toBe(true);
    const { value } = newState(res);
    expect(value).toMatchObject({ afterInstall: true, installationId: "42" });
    // The sign-in that follows waits on no install page, so another update stops here.
    const again = await comeBack(update, null, { [`github_oauth_state_${String(value.state).slice(0, 16)}`]: value });
    expect(again.headers.get("location")).toBe(NOTICE);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("stores nothing while it is off, and lets the page load the list again", async () => {
    const res = await comeBack(update, off);
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=updated`);
    expect(isCleared(res, STATE_COOKIE)).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("takes two tabs of one Client as one, and does not guess between two Clients", async () => {
    const other = `github_oauth_state_${second.slice(0, 16)}`;
    const same = await comeBack(update, off, { [other]: { state: second, clientId: CLIENT } });
    expect(same.headers.get("location")).toContain("?github=updated");
    const two = await comeBack(update, off, {
      [other]: { state: second, clientId: "11111111-2222-4333-8444-555555555555" },
    });
    expect(two.headers.get("location")).toBe(NOTICE);
    expect(two.headers.getSetCookie()).toEqual([]);
  });

  it.each([installing, off])("says an install was requested, on or off", async (cookie) => {
    for (const query of ["setup_action=request", `setup_action=request&state=${STATE}`]) {
      const res = await comeBack(query, cookie);
      expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?github=requested`);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("goes to the notice when nothing waits on the install page", async () => {
    expect((await comeBack(update, null)).headers.get("location")).toBe(NOTICE);
    expect((await comeBack(update, signingIn)).headers.get("location")).toBe(NOTICE);
  });
});

const handover = { ...signingIn, code: "abc" };

async function finish(cookie: unknown = handover, body: unknown = { client_id: CLIENT, flow: FLOW }) {
  const { POST } = await import("@/app/api/auth/github/finish/route");
  const res = await POST(new NextRequest(`${APP}/api/auth/github/finish`, {
    method: "POST",
    headers: { cookie: cookieHeader({ session: "s1", ...(cookie ? { [CODE_COOKIE]: cookie } : {}) }) },
    body: JSON.stringify(body),
  }));
  return { status: res.status, body: (await res.json()) as Record<string, unknown>, cleared: isCleared(res, CODE_COOKIE) };
}

describe("finish", () => {
  it("sends the code and its verifier to the API, and spends the cookie", async () => {
    fetchMock.mockResolvedValue(json({ status: "connected", account_identifier: null }));
    const { body, cleared } = await finish();
    expect(body).toEqual({ status: "connected", account_identifier: null });
    expect(cleared).toBe(true);
    expect(fetchMock.mock.calls[0][0]).toBe(`http://localhost:8000/api/v1/clients/${CLIENT}/connections/github/callback`);
    expect(sentBody()).toEqual({ code: "abc", code_verifier: "v", choose: false, installation_id: null });
  });

  it("sends where the person came from", async () => {
    fetchMock.mockResolvedValue(json({ status: "choose" }));
    await finish({ ...handover, choose: true, installationId: "42" });
    expect(sentBody()).toMatchObject({ choose: true, installation_id: "42" });
  });

  it("asks for an install only once", async () => {
    fetchMock.mockImplementation(async () => json({ status: "install" }));
    expect((await finish()).body.status).toBe("install");
    expect((await finish({ ...handover, afterInstall: true })).body.status).toBe("not_listed");
  });

  it("passes the API's refusal on", async () => {
    const refusal = { detail: { error: { code: "GITHUB_SIGN_IN_FAILED", message: "No." } } };
    fetchMock.mockResolvedValue(json(refusal, 502));
    expect(await finish()).toEqual({ status: 502, body: refusal, cleared: true });
  });

  it("answers when the API does not", async () => {
    fetchMock.mockRejectedValue(new Error("down"));
    expect(await finish()).toMatchObject({ status: 502, cleared: true });
  });

  it.each([
    ["no cookie", null, { client_id: CLIENT, flow: FLOW }],
    ["another client", handover, { client_id: "11111111-2222-4333-8444-555555555555", flow: FLOW }],
    ["another flow", handover, { client_id: CLIENT, flow: "0".repeat(16) }],
    ["no flow", handover, { client_id: CLIENT }],
    ["no body", handover, null],
  ])("refuses with %s and leaves the cookie of the other tab", async (_name, cookie, body) => {
    expect(await finish(cookie, body)).toMatchObject({ status: 409, cleared: false });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
