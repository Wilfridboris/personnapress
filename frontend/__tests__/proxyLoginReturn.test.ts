// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SignJWT } from "jose";
import { NextRequest } from "next/server";

const ORIGIN = "http://localhost:3000";
const SECRET = "test-only-secret";

beforeEach(() => {
  vi.stubEnv("JWT_SECRET", SECRET);
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
});
afterEach(() => vi.unstubAllEnvs());

type Session = "valid" | "broken" | "new" | "unverified";

/** Where the proxy sends a request, and the cookies it sets besides the session. */
async function answer(path: string, session?: Session, returnCookie?: string) {
  const { proxy } = await import("@/proxy");
  const claims = { verified: session !== "unverified", onboarding_completed: session === "valid", user_id: "u", plan_tier: "growth" };
  const jwt =
    session === "broken"
      ? "broken"
      : await new SignJWT(claims).setProtectedHeader({ alg: "HS256" }).sign(new TextEncoder().encode(SECRET));
  const cookies = [session && `session=${jwt}`, returnCookie && `login_return=${returnCookie}`].filter(Boolean);
  const headers: Record<string, string> = cookies.length > 0 ? { cookie: cookies.join("; ") } : {};
  const response = await proxy(new NextRequest(new URL(path, ORIGIN), { headers }));
  return {
    location: response.headers.get("location")?.replace(ORIGIN, "") ?? null,
    cookies: response.headers.getSetCookie(),
  };
}

const through = async (path: string, session?: Session) => (await answer(path, session)).location;

// Creating an access token needs a sign-in newer than the last password reset,
// so someone still signed in must be able to open /login from that page.
describe("proxy while signed in", () => {
  it.each([
    ["/login?next=ai-agents", null],
    ["/login?next=ai-agents&error=oauth_failed", null],
    ["/forgot-password?next=ai-agents", null],
    ["/login", "/dashboard"],
    ["/forgot-password", "/dashboard"],
    ["/login?next=https://evil.example", "/dashboard"],
    ["/register?next=ai-agents", "/account/ai-agents"],
    ["/register?next=https://evil.example", "/dashboard"],
    ["/register", "/dashboard"],
    ["/mcp-server", null],
    ["/mcp-server/docs", null],
  ])("%s redirects to %s", async (path, location) => {
    expect(await through(path, "valid")).toBe(location);
  });

  it("does not open /login for the key while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(await through("/login?next=ai-agents", "valid")).toBe("/dashboard");
    expect(await through("/register?next=ai-agents", "valid")).toBe("/dashboard");
  });
});

const KEPT = /^login_return=ai-agents-cursor; Path=\/; Expires=[^;]+; Max-Age=7200; HttpOnly; SameSite=lax$/i;
const REMOVED = /^login_return=;.*Expires=Thu, 01 Jan 1970/;

describe("the way to AI agents for a new account", () => {
  it("keeps the app through the login page, only as an id the app list knows", async () => {
    expect(await through("/account/ai-agents?app=cursor")).toBe("/login?next=ai-agents-cursor");
    expect(await through("/account/ai-agents?app=cursor", "broken")).toBe("/login?next=ai-agents-cursor");
    for (const app of ["nope", "", "//evil.example", "cursor%26next=x", "__proto__"]) {
      expect(await through(`/account/ai-agents?app=${app}`), app).toBe("/login?next=ai-agents");
    }
    expect(await through("/register?next=ai-agents-cursor", "valid")).toBe("/account/ai-agents?app=cursor");
    // No other page has a key, whatever its address says.
    expect(await answer("/clients?app=cursor")).toEqual({ location: "/login", cookies: [] });
  });

  it("remembers the page while an email is verified and onboarding is open", async () => {
    for (const [session, path] of [["new", "/onboarding"], ["unverified", "/verify-email"]] as const) {
      const { location, cookies } = await answer("/account/ai-agents?app=cursor", session);
      expect(location).toBe(path);
      expect(cookies).toEqual([expect.stringMatching(KEPT)]);
    }
  });

  it("takes the key from the sign-up form, and removes an old one when there is none", async () => {
    expect(await answer("/verify-email?next=ai-agents-cursor")).toEqual({ location: null, cookies: [expect.stringMatching(KEPT)] });
    for (const next of ["", "nope", "//evil.example"]) {
      const { cookies } = await answer(`/verify-email?next=${next}`, undefined, "ai-agents");
      expect(cookies, next).toEqual([expect.stringMatching(REMOVED)]);
    }
  });

  it("forgets the key on arrival", async () => {
    expect((await answer("/account/ai-agents", "valid", "ai-agents")).cookies).toEqual([expect.stringMatching(REMOVED)]);
  });

  it.each([
    ["/verify-email", undefined, null],
    ["/verify-email?email=a@example.com", undefined, null],
    ["/verify-email/confirm?token=t", undefined, null],
    ["/register", undefined, null],
    ["/register?next=ai-agents", undefined, null],
    ["/dashboard", undefined, "/login"],
    ["/dashboard", "new", "/onboarding"],
    ["/dashboard", "unverified", "/verify-email"],
    ["/dashboard", "valid", null],
    ["/onboarding", "new", null],
    ["/onboarding", "valid", "/dashboard"],
    ["/account/ai-agents", "valid", null],
  ] as const)("%s with session %s sets no cookie", async (path, session, location) => {
    expect(await answer(path, session)).toEqual({ location, cookies: [] });
  });

  it("keeps nothing while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(await answer("/account/ai-agents?app=cursor", "new")).toEqual({ location: "/onboarding", cookies: [] });
    expect(await answer("/account/ai-agents?app=cursor")).toEqual({ location: "/login", cookies: [] });
  });
});

// Story 35-5. The page shows its own signed-out, unverified and unfinished states.
describe("the way to the consent page", () => {
  const PATHS = ["/oauth/start?request=x", "/oauth/consent", "/oauth/request", "/oauth/allow", "/oauth/cancel"];

  it.each([undefined, "valid", "new", "unverified", "broken"] as const)("is open with session %s, and touches no cookie", async (session) => {
    for (const path of PATHS) expect(await answer(path, session, "connect-app"), path).toEqual({ location: null, cookies: [] });
    expect(await through("/oauthx", undefined)).toBe("/login");
  });

  it("opens the login page for someone signed in, and sends the sign-up link of one to consent", async () => {
    expect(await through("/login?next=connect-app", "valid")).toBeNull();
    expect(await through("/register?next=connect-app", "valid")).toBe("/oauth/consent");
  });

  it("is kept through sign-up", async () => {
    const { cookies } = await answer("/verify-email?next=connect-app");
    expect(cookies).toEqual([expect.stringMatching(/^login_return=connect-app; Path=\/; .*Max-Age=600; HttpOnly/i)]);
  });
});

describe("proxy while signed out", () => {
  it.each([undefined, "broken"] as const)("brings the AI agents page back after a sign-in, session %s", async (session) => {
    expect(await through("/account/ai-agents", session)).toBe("/login?next=ai-agents");
    expect(await through("/account", session)).toBe("/login");
    expect(await through("/dashboard", session)).toBe("/login");
  });

  it("uses the plain login page while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(await through("/account/ai-agents")).toBe("/login");
  });

  // Switched off, the pages are a 404 of their own, not a login page.
  it.each(["true", "false"])("opens the public MCP pages with the switch %s", async (on) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", on);
    expect(await through("/mcp-server")).toBeNull();
    expect(await through("/mcp-server/docs")).toBeNull();
    expect(await through("/register?next=ai-agents")).toBeNull();
    expect(await through("/mcp-server-other")).toBe("/login");
  });
});
