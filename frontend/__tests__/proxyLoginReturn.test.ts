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

async function through(path: string, session?: "valid" | "broken") {
  const { proxy } = await import("@/proxy");
  const jwt =
    session === "valid"
      ? await new SignJWT({ verified: true, onboarding_completed: true, user_id: "u", plan_tier: "growth" })
          .setProtectedHeader({ alg: "HS256" })
          .sign(new TextEncoder().encode(SECRET))
      : "broken";
  const headers: Record<string, string> = session ? { cookie: `session=${jwt}` } : {};
  const response = await proxy(new NextRequest(new URL(path, ORIGIN), { headers }));
  return response.headers.get("location")?.replace(ORIGIN, "") ?? null;
}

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
    ["/register?next=ai-agents", "/dashboard"],
  ])("%s redirects to %s", async (path, location) => {
    expect(await through(path, "valid")).toBe(location);
  });

  it("does not open /login for the key while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(await through("/login?next=ai-agents", "valid")).toBe("/dashboard");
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
});
