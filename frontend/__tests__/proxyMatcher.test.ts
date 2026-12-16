import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

// The proxy runs only on paths its matcher accepts. Static media must be
// skipped, or a signed-out visitor is sent to /login instead of the file.
let matcher: RegExp;

beforeAll(async () => {
  vi.stubEnv("JWT_SECRET", "test-only-secret");
  const { config } = await import("@/proxy");
  matcher = new RegExp(`^${config.matcher[0]}$`);
});

afterAll(() => {
  vi.unstubAllEnvs();
});

describe("proxy matcher", () => {
  it.each([
    "/videos/personpress-demo-16x9.mp4",
    "/images/landing/personpress-demo-poster.png",
    "/any/folder/clip.webm",
    "/fonts/inter.woff2",
  ])("skips the static file %s", (path) => {
    expect(matcher.test(path)).toBe(false);
  });

  it.each(["/dashboard", "/", "/login", "/campaigns/123", "/calendar"])("runs on the page %s", (path) => {
    expect(matcher.test(path)).toBe(true);
  });
});
