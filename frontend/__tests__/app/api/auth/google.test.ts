// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET as initiate } from "@/app/api/auth/google/initiate/route";
import { GET as callback } from "@/app/api/auth/google/callback/route";

const ORIGIN = "http://localhost:3000";
const SESSION = "session=new-jwt; HttpOnly; Path=/; SameSite=lax";

const request = (path: string, cookie = "") =>
  new NextRequest(new URL(path, ORIGIN), { headers: cookie ? { cookie } : {} });

/** The cookies of a response as the browser gets them: name to value. */
function setCookies(res: Response): Record<string, string> {
  return Object.fromEntries(res.headers.getSetCookie().map((c) => c.split(";")[0].split("=") as [string, string]));
}

function stubGoogle(redirect_url: string, fail?: "token" | "profile" | "backend" | "network") {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (fail === "network") throw new TypeError("fetch failed");
      const step = url.includes("oauth2.googleapis.com") ? "token" : url.includes("userinfo") ? "profile" : "backend";
      if (step === fail) return Response.json({}, { status: 400 });
      const headers = step === "backend" ? { "set-cookie": SESSION } : undefined;
      return Response.json({ access_token: "t", id_token: "signed", sub: "s", email: "e", redirect_url }, { headers });
    }),
  );
}

const OK = "/api/auth/google/callback?code=c&state=s";

beforeEach(() => vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true"));
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("starting with Google", () => {
  it("keeps the way back to an app's request no longer than the request lives", async () => {
    const kept = await initiate(request("/api/auth/google/initiate?next=connect-app"));
    expect(kept.cookies.get("login_return")).toMatchObject({ value: "connect-app", maxAge: 600 });
  });

  it("keeps a known key and clears an old one otherwise", async () => {
    const kept = await initiate(request("/api/auth/google/initiate?next=ai-agents"));
    expect(kept.cookies.get("login_return")).toMatchObject({ value: "ai-agents", httpOnly: true });
    for (const query of ["", "?next=//evil.example"]) {
      const res = await initiate(request(`/api/auth/google/initiate${query}`));
      expect(setCookies(res)).toMatchObject({ login_return: "", oauth_state: expect.stringMatching(/.+/) });
    }
  });
});

describe("coming back from Google", () => {
  it.each([
    ["/dashboard", "login_return=ai-agents", "/account/ai-agents"],
    ["/dashboard", "login_return=ai-agents-cursor", "/account/ai-agents?app=cursor"],
    ["/dashboard", "login_return=connect-app", "/oauth/consent"],
    ["/dashboard", "login_return=/oauth/consent", "/dashboard"],
    ["/onboarding", "login_return=//evil.example", "/onboarding"],
    ["/onboarding", "x=1", "/onboarding"],
    ["/dashboard", "login_return=//evil.example", "/dashboard"],
    ["/dashboard", "x=1", "/dashboard"],
  ])("%s with %s leads to %s, signed in", async (redirect_url, cookie, path) => {
    stubGoogle(redirect_url);
    const res = await callback(request(OK, `oauth_state=s; ${cookie}`));
    expect(res.headers.get("location")).toBe(ORIGIN + path);
    expect(setCookies(res)).toEqual({ session: "new-jwt", oauth_state: "", login_return: "" });
  });

  it("keeps the way back to an app's request no longer than the request lives, for a new account too", async () => {
    stubGoogle("/onboarding");
    const res = await callback(request(OK, "oauth_state=s; login_return=connect-app"));
    const kept = res.headers.getSetCookie().find((c) => c.startsWith("login_return="));
    expect(kept).toMatch(/^login_return=connect-app;.*Max-Age=600/);
    expect(setCookies(res).session).toBe("new-jwt");
  });

  it("keeps the key for a new account until onboarding is finished", async () => {
    stubGoogle("/onboarding");
    const res = await callback(request(OK, "oauth_state=s; login_return=ai-agents-cursor"));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/onboarding`);
    expect(setCookies(res)).toEqual({ session: "new-jwt", oauth_state: "", login_return: "ai-agents-cursor" });
    const kept = res.headers.getSetCookie().find((c) => c.startsWith("login_return="))!;
    expect(kept).toMatch(/Max-Age=7200/);
    expect(kept).toMatch(/HttpOnly/i);
  });

  it("goes to the Dashboard with a key while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    stubGoogle("/dashboard");
    const res = await callback(request(OK, "oauth_state=s; login_return=ai-agents"));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/dashboard`);
    expect(setCookies(res).session).toBe("new-jwt");
  });

  const FAILURES = [
    ["canceled", "/api/auth/google/callback?error=access_denied&state=s", undefined],
    ["another state", "/api/auth/google/callback?code=c&state=other", undefined],
    ["a refused code", OK, "token"],
    ["no profile", OK, "profile"],
    ["a backend refusal", OK, "backend"],
    ["no network", OK, "network"],
  ] as const;

  it.each(FAILURES)("after %s, someone signing in again gets back to the login page", async (_name, path, fail) => {
    stubGoogle("/dashboard", fail);
    const res = await callback(request(path, "oauth_state=s; login_return=ai-agents; session=old"));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/login?next=ai-agents&error=oauth_failed`);
    expect(setCookies(res)).toEqual({ login_return: "" });
  });

  it.each(FAILURES)("after %s without a key, nothing changes", async (_name, path, fail) => {
    stubGoogle("/dashboard", fail);
    const res = await callback(request(path, "oauth_state=s"));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/register?error=oauth_failed`);
    expect(res.headers.getSetCookie()).toEqual([]);
  });

  it("clears an unknown key after a failure too", async () => {
    stubGoogle("/dashboard", "token");
    const res = await callback(request(OK, "oauth_state=s; login_return=nope"));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/register?error=oauth_failed`);
    expect(setCookies(res)).toEqual({ login_return: "" });
  });
});
