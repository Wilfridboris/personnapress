import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET } from "@/app/api/auth/github/callback/route";

const CLIENT = "0b0e8c1e-6d0f-4a53-9d5e-0d5f6c1f2a3b";

function callback(status: number) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status })));
  const request = new NextRequest("http://localhost:3000/api/auth/github/callback?installation_id=123&state=s");
  request.cookies.set("github_oauth_state", JSON.stringify({ state: "s", clientId: CLIENT }));
  return GET(request);
}

describe("GitHub callback when the API refuses", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    [409, "This GitHub account is already connected to another PersonPress account."],
    [400, "GitHub connection failed. Try again."],
  ])("says why for %i", async (status, message) => {
    const location = new URL((await callback(status)).headers.get("location") ?? "");
    expect(location.pathname).toBe(`/clients/${CLIENT}/connections`);
    expect(location.searchParams.get("error")).toBe(message);
  });
});
