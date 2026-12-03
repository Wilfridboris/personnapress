/**
 * Connection callbacks whose state cookie is missing, malformed or does not
 * match go to one fixed notice on /clients, with no provider or free text.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";

const NOTICE = "http://localhost:3000/clients?error=connection_not_finished";
const CLIENT_ID = "11111111-2222-4333-8444-555555555555";

beforeEach(() => {
  vi.resetModules();
  process.env.APP_URL = "http://localhost:3000";
  process.env.BACKEND_URL = "http://localhost:8000";
});

afterEach(() => {
  vi.unstubAllGlobals();
});

type Route = { GET: (req: NextRequest) => Promise<Response> };

const PROVIDERS = [
  { name: "linkedin", cookie: "oauth_state_linkedin", load: () => import("@/app/api/auth/linkedin/callback/route") },
  { name: "meta", cookie: "oauth_state_meta", load: () => import("@/app/api/auth/meta/callback/route") },
  { name: "threads", cookie: "oauth_state_threads", load: () => import("@/app/api/auth/threads/callback/route") },
  { name: "wordpress-com", cookie: "oauth_state_wpcom", load: () => import("@/app/api/auth/wordpress-com/callback/route") },
  { name: "x", cookie: "oauth_state_x", load: () => import("@/app/api/auth/x/callback/route") },
] as const;

function request(path: string, cookie?: string): NextRequest {
  return new NextRequest(`http://localhost:3000${path}`, cookie ? { headers: { cookie } } : undefined);
}

function cookieFor(name: string, data: unknown): string {
  return `${name}=${encodeURIComponent(JSON.stringify(data))}`;
}

/** The named cookie itself is expired (empty value and Max-Age=0 on its own Set-Cookie). */
function expectCookieCleared(res: Response, name: string) {
  const entries = res.headers.getSetCookie().filter((c) => c.startsWith(`${name}=`));
  expect(entries).toHaveLength(1);
  expect(entries[0]).toMatch(new RegExp(`^${name}=;`));
  expect(entries[0].toLowerCase()).toMatch(/max-age=0|expires=thu, 01 jan 1970/);
}

describe.each(PROVIDERS)("GET /api/auth/$name/callback with the state lost", ({ name, cookie, load }) => {
  const valid = cookieFor(cookie, { state: "right", clientId: CLIENT_ID, codeVerifier: "v" });

  it("goes to the notice when the cookie is missing", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?code=abc&state=right`));
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(NOTICE);
  });

  it("goes to the notice when the cookie is malformed", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?code=abc&state=right`, `${cookie}=not-json`));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, cookie);
  });

  it("goes to the notice when the cookie has no valid client", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(
      request(`/api/auth/${name}/callback?code=abc&state=right`, cookieFor(cookie, { state: "right", clientId: "../x" })),
    );
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, cookie);
  });

  it("goes to the notice when the cookie has an empty state", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?code=abc`, cookieFor(cookie, { state: "", clientId: CLIENT_ID })));
    expect(res.headers.get("location")).toBe(NOTICE);
  });

  it("goes to the notice when the state does not match", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?code=abc&state=wrong`, valid));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, cookie);
  });

  it("goes to the notice on a provider error with no cookie, and drops the provider text", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(
      request(`/api/auth/${name}/callback?error=access_denied&error_description=Injected+words&state=right`),
    );
    const location = res.headers.get("location") ?? "";
    expect(location).toBe(NOTICE);
    expect(decodeURIComponent(location)).not.toMatch(/access_denied|Injected/);
  });

  it("goes to the notice on a provider error whose state does not match", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?error=access_denied&error_description=Injected&state=wrong`, valid));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, cookie);
  });

  it("keeps a provider error with a matching state on the client's connections", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?error=access_denied&state=right`, valid));
    const location = decodeURIComponent(res.headers.get("location") ?? "");
    expect(location).toContain(`/clients/${CLIENT_ID}/connections?error=`);
    expect(location).toContain("Try connecting again.");
    expect(location).not.toMatch(/Please/);
  });

  it("keeps a provider error with no state on the client's connections", async () => {
    const { GET } = (await load()) as Route;
    const res = await GET(request(`/api/auth/${name}/callback?error=access_denied`, valid));
    const location = decodeURIComponent(res.headers.get("location") ?? "");
    expect(location).toContain(`/clients/${CLIENT_ID}/connections?error=`);
    expect(location).toContain("Try connecting again.");
  });
});

describe("GET /api/auth/threads/callback ordering", () => {
  const load = () => import("@/app/api/auth/threads/callback/route") as Promise<Route>;
  const valid = cookieFor("oauth_state_threads", { state: "right", clientId: CLIENT_ID });

  it("sends a missing code with no cookie to the notice", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/threads/callback?state=right"));
    expect(res.headers.get("location")).toBe(NOTICE);
  });

  it("sends a mismatched state with no code to the notice", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/threads/callback?state=wrong", valid));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, "oauth_state_threads");
  });

  it("reports a missing code on the client's connections once the state matches", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/threads/callback?state=right", valid));
    const location = decodeURIComponent(res.headers.get("location") ?? "");
    expect(location).toContain(`/clients/${CLIENT_ID}/connections?error=`);
    expect(location).toContain("No authorization code received from Threads. Try connecting again.");
  });
});

describe("GET /api/auth/github/callback with the state lost", () => {
  const load = () => import("@/app/api/auth/github/callback/route") as Promise<Route>;
  const github = (data: unknown) => cookieFor("github_oauth_state", data);

  it("goes to the notice when the cookie is missing", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?installation_id=42&state=right"));
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(NOTICE);
  });

  it("goes to the notice when the cookie is malformed", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?installation_id=42&state=right", "github_oauth_state=not-json"));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, "github_oauth_state");
  });

  it("goes to the notice when the cookie has no valid client", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?installation_id=42&state=right", github({ state: "right", clientId: "nope" })));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, "github_oauth_state");
  });

  it("goes to the notice when the state does not match", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?installation_id=42&state=wrong", github({ state: "right", clientId: CLIENT_ID })));
    expect(res.headers.get("location")).toBe(NOTICE);
    expectCookieCleared(res, "github_oauth_state");
  });

  it("goes to the notice when neither the cookie nor the query has a state", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?installation_id=42", github({ clientId: CLIENT_ID })));
    expect(res.headers.get("location")).toBe(NOTICE);
  });

  it("sends a missing installation to the client's connections once the state is valid", async () => {
    const { GET } = await load();
    const res = await GET(request("/api/auth/github/callback?state=right", github({ state: "right", clientId: CLIENT_ID })));
    expect(res.headers.get("location")).toContain(`/clients/${CLIENT_ID}/connections?error=`);
  });

  it("treats an install waiting for an organization owner as requested", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const { GET } = await load();
    const res = await GET(
      request("/api/auth/github/callback?setup_action=request&state=right", github({ state: "right", clientId: CLIENT_ID })),
    );
    expect(res.headers.get("location")).toBe(`http://localhost:3000/clients/${CLIENT_ID}/connections?success=github-requested`);
    expect(fetchMock).not.toHaveBeenCalled();
    expectCookieCleared(res, "github_oauth_state");
  });

  it("accepts the update flow without a state and connects", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }));
    const { GET } = await load();
    const res = await GET(
      request("/api/auth/github/callback?installation_id=42&setup_action=update", github({ state: "right", clientId: CLIENT_ID })),
    );
    expect(res.headers.get("location")).toBe(`http://localhost:3000/clients/${CLIENT_ID}/connections?success=github`);
  });
});
