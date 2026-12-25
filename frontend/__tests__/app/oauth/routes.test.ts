// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET as start } from "@/app/oauth/start/route";
import { GET as view } from "@/app/oauth/request/route";
import { POST as allow } from "@/app/oauth/allow/route";
import { POST as cancel } from "@/app/oauth/cancel/route";
import { REQUEST_SECONDS } from "@/lib/loginReturn";
import nextConfig from "@/next.config";
// The other half: backend/tests/mcp/test_sign_in_rules.py.
import contract from "../../../../shared/fixtures/oauth-routes.json";

const ORIGIN = "http://localhost:3000";
const TICKET = "t".repeat(43);
const KEY = "k".repeat(43);
const OTHER = "o".repeat(43);

const backend = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
const sent = () => {
  const [url, init] = backend.mock.calls[0];
  return { url, init, headers: init.headers as Record<string, string> };
};
/** What was asked, as the shared list writes it, and the rules every question follows. */
const asked = () => {
  const { url, init } = sent();
  expect(init.redirect).toBe("error"); // the key never follows to another address
  expect(init.cache).toBe("no-store");
  expect(init.signal).toBeInstanceOf(AbortSignal);
  const base = "http://localhost:8000/api/v1";
  expect(url.startsWith(base)).toBe(true);
  return [init.method, url.slice(base.length)];
};

function request(path: string, { cookie, ...init }: { cookie?: string; method?: string; body?: string; headers?: Record<string, string> } = {}) {
  return new NextRequest(new URL(path, ORIGIN), { ...init, headers: { ...init.headers, ...(cookie && { cookie }) } });
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  backend.mockReset();
  vi.stubGlobal("fetch", backend);
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const cookieOf = (response: Response, name = "oauth_request") =>
  response.headers.getSetCookie().find((c) => c.startsWith(`${name}=`));

describe("opening an app's link", () => {
  it("moves the secret into a cookie no script reads, and out of the address", async () => {
    backend.mockResolvedValue(Response.json({ key: KEY }));
    const response = await start(request(`/oauth/start?request=${TICKET}`));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/oauth/consent");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(cookieOf(response)).toMatch(new RegExp(`^oauth_request=${KEY}; Path=/oauth; .*Max-Age=600; HttpOnly; SameSite=lax$`, "i"));
    // The ticket goes in a header: addresses end up in logs.
    expect(asked()).toEqual(contract.claim);
    expect(sent().headers).toEqual({ "X-OAuth-Ticket": TICKET });
  });

  it("is only for https in production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    backend.mockResolvedValue(Response.json({ key: KEY }));
    expect(cookieOf(await start(request(`/oauth/start?request=${TICKET}`)))).toMatch(/; Secure/);
  });

  it("shows the browser's own key again, so its link can be opened twice", async () => {
    backend.mockResolvedValue(Response.json({ key: KEY }));
    await start(request(`/oauth/start?request=${TICKET}`, { cookie: `oauth_request=${KEY}` }));
    expect(sent().headers).toEqual({ "X-OAuth-Ticket": TICKET, "X-OAuth-Key": KEY });
  });

  it.each([
    [410, {}, "expired"],
    [404, {}, "invalid"],
    [429, {}, "unavailable"],
    [500, {}, "unavailable"],
    [200, { key: "x; Path=/" }, "unavailable"],
  ])("an answer of %s leaves %s as state %s, in place of an older key", async (status, body, value) => {
    backend.mockResolvedValue(Response.json(body, { status }));
    const response = await start(request(`/oauth/start?request=${TICKET}`, { cookie: `oauth_request=${OTHER}` }));
    expect(response.headers.get("location")).toBe("/oauth/consent");
    expect(cookieOf(response)).toMatch(new RegExp(`^oauth_request=${value};`));
  });

  it("says so when the backend cannot be reached", async () => {
    backend.mockRejectedValue(new TypeError("fetch failed"));
    expect(cookieOf(await start(request(`/oauth/start?request=${TICKET}`)))).toMatch(/^oauth_request=unavailable;/);
  });

  it.each(["", "?request=", "?request=short", `?request=${TICKET}%0d%0aX: y`, `?request=${TICKET}&next=//evil.example`, "?next=https://evil.example"])(
    "leads nowhere but to consent for %j",
    async (query) => {
      backend.mockResolvedValue(Response.json({}, { status: 404 }));
      const response = await start(request(`/oauth/start${query}`));
      expect(response.headers.get("location")).toBe("/oauth/consent");
      expect(cookieOf(response)).toMatch(/^oauth_request=invalid;/);
      if (!query.includes(`${TICKET}&`)) expect(backend).not.toHaveBeenCalled();
    },
  );
});

describe("reading the request", () => {
  it("passes on who is signed in and the key, and nothing else", async () => {
    backend.mockResolvedValue(Response.json({ state: "expired" }));
    const response = await view(request("/oauth/request", {
      cookie: `oauth_request=${KEY}; session=jwt.a.b; other=1`,
      headers: { origin: "https://evil.example", "x-oauth-key": OTHER },
    }));
    expect(asked()).toEqual(contract.request);
    expect(sent().headers).toEqual({ "X-OAuth-Key": KEY, Cookie: "session=jwt.a.b" });
    expect(await response.json()).toEqual({ state: "expired" });
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("cannot be made to send a second cookie", async () => {
    backend.mockResolvedValue(Response.json({ state: "expired" }));
    await view(request("/oauth/request", { cookie: `oauth_request=${KEY}; session=a%3B%20session%3Db` }));
    expect(sent().headers.Cookie).toBe("session=a%3B%20session%3Db");
  });

  it.each([
    [undefined, "expired"],
    ["expired", "expired"],
    ["invalid", "invalid"],
    ["unavailable", "unavailable"],
    ["<script>", "expired"],
    ["ready", "expired"],
  ])("cookie %s is state %s, without asking", async (value, state) => {
    const response = await view(request("/oauth/request", { cookie: value && `oauth_request=${value}` }));
    expect(await response.json()).toEqual({ state });
    expect(backend).not.toHaveBeenCalled();
  });

  it.each(["verify_email", "finish_setup"])("%s: comes back here after onboarding, by a fixed key", async (state) => {
    backend.mockResolvedValue(Response.json({ state }));
    const response = await view(request("/oauth/request", { cookie: `oauth_request=${KEY}` }));
    expect(cookieOf(response, "login_return")).toMatch(/^login_return=connect-app; Path=\/; .*Max-Age=600; HttpOnly/i);
    // No longer than this request lives.
    backend.mockResolvedValue(Response.json({ state, expires_in: 95 }));
    const later = await view(request("/oauth/request", { cookie: `oauth_request=${KEY}` }));
    expect(cookieOf(later, "login_return")).toMatch(/Max-Age=95;/);
  });

  it("gives up on a backend that does not answer", async () => {
    const limit = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(limit.signal);
    backend.mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init.signal!.addEventListener("abort", () => reject(init.signal!.reason));
    }));
    const pending = view(request("/oauth/request", { cookie: `oauth_request=${KEY}` }));
    await vi.waitFor(() => expect(timeout).toHaveBeenCalledExactlyOnceWith(15_000));
    limit.abort(new DOMException("The operation timed out.", "TimeoutError"));
    expect((await pending).status).toBe(502);
    timeout.mockRestore();
  });

  it("forgets that key on arrival, and leaves another one alone", async () => {
    backend.mockImplementation(async () => Response.json({ state: "ready" }));
    const arrived = await view(request("/oauth/request", { cookie: `oauth_request=${KEY}; login_return=connect-app` }));
    expect(cookieOf(arrived, "login_return")).toMatch(/^login_return=;.*1970/);
    const other = await view(request("/oauth/request", { cookie: `oauth_request=${KEY}; login_return=ai-agents` }));
    expect(cookieOf(other, "login_return")).toBeUndefined();
  });

  it("hides what went wrong behind it", async () => {
    backend.mockResolvedValue(new Response("Traceback secret", { status: 500 }));
    const response = await view(request("/oauth/request", { cookie: `oauth_request=${KEY}` }));
    expect(response.status).toBe(502);
    expect(await response.text()).not.toContain("secret");
  });
});

describe.each([["allow", allow], ["cancel", cancel]] as const)("%s", (path, decide) => {
  const body = JSON.stringify({ request_id: "r", email: "a@example.com", level: "draft" });
  const post = (headers: Record<string, string> = {}, cookie = `oauth_request=${KEY}; session=jwt`) =>
    decide(request(`/oauth/${path}`, { method: "POST", body, headers, cookie }));

  // The backend refuses any page but ours. It can only do that when it is told the truth.
  it.each([["https://evil.example"], ["null"], [ORIGIN]])("hands on the origin %s as the browser sent it", async (origin) => {
    backend.mockResolvedValue(Response.json({ redirect_to: "https://chatgpt.com/cb?code=c" }));
    await post({ origin });
    expect(asked()).toEqual(contract[path]);
    expect(sent().headers["Content-Type"]).toBe("application/json");
    expect(sent().headers.Origin).toBe(origin);
    expect(sent().headers).toMatchObject({ "X-OAuth-Key": KEY, Cookie: "session=jwt" });
    expect(sent().init.body).toBe(body);
  });

  it("does not make up an origin", async () => {
    backend.mockResolvedValue(Response.json({}, { status: 403 }));
    const response = await post();
    expect(sent().headers).not.toHaveProperty("Origin");
    expect(response.status).toBe(403);
  });

  it("answers without the backend when this browser has no request", async () => {
    expect((await post({}, "session=jwt")).status).toBe(410);
    expect((await post({}, "oauth_request=invalid")).status).toBe(404);
    expect(backend).not.toHaveBeenCalled();
  });

  it("is never kept by a cache, and says when there was no answer", async () => {
    backend.mockResolvedValueOnce(Response.json({ redirect_to: "https://chatgpt.com/cb?code=c" }));
    expect((await post({ origin: ORIGIN })).headers.get("cache-control")).toBe("no-store");
    backend.mockRejectedValueOnce(new TypeError("fetch failed"));
    expect((await post({ origin: ORIGIN })).status).toBe(502);
  });

  it("refuses a body that is too long", async () => {
    const long = await decide(request(`/oauth/${path}`, { method: "POST", body: "x".repeat(5000), cookie: `oauth_request=${KEY}` }));
    expect(long.status).toBe(400);
    expect(backend).not.toHaveBeenCalled();
  });
});

it("is a 404 while the switch is off, and asks nothing", async () => {
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
  const cookie = `oauth_request=${KEY}`;
  const replies = await Promise.all([
    start(request(`/oauth/start?request=${TICKET}`)),
    view(request("/oauth/request", { cookie })),
    allow(request("/oauth/allow", { method: "POST", body: "{}", cookie })),
    cancel(request("/oauth/cancel", { method: "POST", body: "{}", cookie })),
  ]);
  expect(replies.map((r) => r.status)).toEqual([404, 404, 404, 404]);
  expect(backend).not.toHaveBeenCalled();
  // A person sees the first one, sent here by an app: a page, not an error for programs.
  expect(replies[0].headers.get("content-type")).toMatch(/^text\/html/);
  expect(replies[0].headers.get("set-cookie")).toBeNull();
  const page = await replies[0].text();
  expect(page).toContain("<h1>AI apps cannot connect right now</h1>");
  expect(page).toContain("Try again later from your AI app.");
  expect(page).not.toContain(TICKET);
  expect(page).not.toMatch(/<script|[\u2013\u2014]/);
});

it("keeps the request as long as the server does", () => {
  expect(REQUEST_SECONDS).toBe(contract.request_seconds);
});

it("4i: forbids framing, keeping, and handing the address on, for every page here", async () => {
  const rule = (await nextConfig.headers!()).find((r) => r.source === "/oauth/:path*")!;
  const headers = Object.fromEntries(rule.headers.map((h) => [h.key, h.value]));
  expect(headers).toMatchObject({
    "Content-Security-Policy": expect.stringContaining("frame-ancestors 'none'"),
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
  });
});
