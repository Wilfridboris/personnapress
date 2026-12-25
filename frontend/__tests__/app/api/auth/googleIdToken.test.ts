import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET } from "@/app/api/auth/google/callback/route";
import { GOOGLE_FAILED } from "@/lib/loginReturn";

const PROFILE = { sub: "108", email: "sarah@acme.example", email_verified: true };

function callback() {
  const request = new NextRequest("http://localhost:3000/api/auth/google/callback?code=c&state=s");
  request.cookies.set("oauth_state", "s");
  return GET(request);
}

/** Google's two answers and ours, in the order the route asks for them. */
function answers(token: Record<string, unknown>) {
  const fetched = vi.fn(async (url: string | URL | Request) => {
    const address = String(url);
    if (address.includes("oauth2.googleapis.com")) return Response.json(token);
    if (address.includes("userinfo")) return Response.json(PROFILE);
    return Response.json({ redirect_url: "/dashboard" }, { headers: { "set-cookie": "session=abc; Path=/" } });
  });
  vi.stubGlobal("fetch", fetched);
  return fetched;
}

const toOurApi = (fetched: ReturnType<typeof answers>) =>
  (fetched.mock.calls as unknown as [string, RequestInit][]).filter(([url]) => url.endsWith("/api/v1/auth/google"));

describe("Google sign-in passes on what Google signed", () => {
  beforeEach(() => vi.unstubAllGlobals());
  afterEach(() => vi.unstubAllGlobals());

  it("sends Google's ID token to the API and signs the person in", async () => {
    const fetched = answers({ access_token: "a", id_token: "signed.by.google" });
    const response = await callback();
    const [[, init]] = toOurApi(fetched);
    expect(JSON.parse(String(init.body)).id_token).toBe("signed.by.google");
    expect(response.headers.get("location")).toBe("http://localhost:3000/dashboard");
    expect(response.headers.get("set-cookie")).toContain("session=abc");
  });

  it.each([{}, { id_token: "" }, { id_token: 7 }])("asks the API nothing without one: %j", async (part) => {
    const fetched = answers({ access_token: "a", ...part });
    const response = await callback();
    expect(toOurApi(fetched)).toHaveLength(0);
    expect(response.headers.get("location")).toContain(`error=${GOOGLE_FAILED}`);
    expect(response.headers.get("set-cookie") ?? "").not.toContain("session=");
  });
});
