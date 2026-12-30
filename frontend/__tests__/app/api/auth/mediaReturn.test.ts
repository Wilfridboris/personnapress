/**
 * Batch 10 (s30): `return_to=media` on the X, LinkedIn, Meta and Threads
 * sign-ins. The start routes keep only the fixed key; the callbacks send a
 * finished sign-in back to "Post my media" step 2 and keep the way back on
 * failure. Any other value keeps today's behaviour.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import {
  connectionsHref,
  mediaReturnPath,
  oauthCallbackTargets,
  oauthStartHref,
  parseOAuthReturnTo,
} from "@/lib/oauthState";

const CLIENT = "11111111-2222-4333-8444-555555555555";
const APP = "http://localhost:3000";

beforeEach(() => {
  vi.restoreAllMocks();
  process.env.APP_URL = APP;
  process.env.NEXT_PUBLIC_X_CLIENT_ID = "x-id";
  process.env.NEXT_PUBLIC_LINKEDIN_CLIENT_ID = "li-id";
  process.env.NEXT_PUBLIC_META_APP_ID = "meta-id";
  process.env.NEXT_PUBLIC_META_OAUTH_CONFIG_ID = "meta-config";
  process.env.NEXT_PUBLIC_THREADS_APP_ID = "threads-id";
  // YouTube's address comes from the API; the others build theirs here.
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ authorize_url: "https://accounts.google.com/x" }))));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function cookieFrom(res: Response, name: string): Record<string, unknown> {
  const setCookie = res.headers.get("set-cookie") ?? "";
  const match = setCookie.match(new RegExp(`${name}=([^;]+)`));
  return JSON.parse(decodeURIComponent(match![1])) as Record<string, unknown>;
}

const START = {
  x: () => import("@/app/api/auth/x/route"),
  linkedin: () => import("@/app/api/auth/linkedin/route"),
  meta: () => import("@/app/api/auth/meta/route"),
  threads: () => import("@/app/api/auth/threads/route"),
  youtube: () => import("@/app/api/auth/youtube/route"),
} as const;

const CALLBACK = {
  x: () => import("@/app/api/auth/x/callback/route"),
  linkedin: () => import("@/app/api/auth/linkedin/callback/route"),
  meta: () => import("@/app/api/auth/meta/callback/route"),
  threads: () => import("@/app/api/auth/threads/callback/route"),
  youtube: () => import("@/app/api/auth/youtube/callback/route"),
} as const;

type Provider = keyof typeof START;
const PROVIDERS: Provider[] = ["x", "linkedin", "meta", "threads", "youtube"];

function callbackRequest(provider: Provider, query: string, returnTo?: string) {
  const cookie = JSON.stringify({
    state: "s1",
    clientId: CLIENT,
    ...(provider === "x" ? { codeVerifier: "v" } : {}),
    ...(returnTo ? { returnTo } : {}),
  });
  return new NextRequest(`${APP}/api/auth/${provider}/callback?${query}`, {
    headers: { cookie: `oauth_state_${provider}=${encodeURIComponent(cookie)}` },
  });
}

describe("oauthState return helpers", () => {
  it("knows only the fixed keys, never a URL", () => {
    expect(parseOAuthReturnTo("media")).toBe("media");
    expect(parseOAuthReturnTo("onboarding")).toBe("onboarding");
    expect(parseOAuthReturnTo("https://evil.example/")).toBeUndefined();
    expect(parseOAuthReturnTo("/campaigns/new/media")).toBeUndefined();
    expect(parseOAuthReturnTo(null)).toBeUndefined();
    expect(parseOAuthReturnTo(3)).toBeUndefined();
  });

  it("builds the Connections and sign-in links with the media return", () => {
    expect(connectionsHref(CLIENT, "media")).toBe(`/clients/${CLIENT}/connections?return_to=media`);
    expect(connectionsHref(CLIENT)).toBe(`/clients/${CLIENT}/connections`);
    expect(oauthStartHref("threads", CLIENT, "media")).toBe(`/api/auth/threads?client_id=${CLIENT}&return_to=media`);
    // Platforms whose callback does not honour it get the plain link.
    expect(oauthStartHref("wordpress-com", CLIENT, "media")).toBe(`/api/auth/wordpress-com?client_id=${CLIENT}`);
    expect(oauthStartHref("x", CLIENT)).toBe(`/api/auth/x?client_id=${CLIENT}`);
  });

  it("builds the step 2 return with the Client and a known provider only", () => {
    expect(mediaReturnPath(CLIENT)).toBe(`/campaigns/new/media?step=2&client=${CLIENT}`);
    expect(mediaReturnPath(CLIENT, "threads")).toBe(`/campaigns/new/media?step=2&client=${CLIENT}&connected=threads`);
    expect(mediaReturnPath(CLIENT, "<b>")).toBe(`/campaigns/new/media?step=2&client=${CLIENT}`);
  });

  it("sends a media success to step 2 and its failures to Connections with the way back", () => {
    const media = oauthCallbackTargets(APP, CLIENT, "media", "x");
    expect(media.successUrl).toBe(`${APP}/campaigns/new/media?step=2&client=${CLIENT}&connected=x`);
    expect(media.errorUrl("No.")).toBe(`${APP}/clients/${CLIENT}/connections?error=No.&return_to=media`);
    const plain = oauthCallbackTargets(APP, CLIENT, "elsewhere", "x");
    expect(plain.successUrl).toBe(`${APP}/clients/${CLIENT}/connections?success=x`);
    expect(plain.errorUrl("No.")).toBe(`${APP}/clients/${CLIENT}/connections?error=No.`);
    expect(oauthCallbackTargets(APP, CLIENT, "onboarding", "x").successUrl).toBe(`${APP}/onboarding?success=x`);
  });
});

describe.each(PROVIDERS)("%s sign-in with return_to=media", (provider) => {
  it("keeps the fixed key in the state cookie", async () => {
    const { GET } = await START[provider]();
    const res = await GET(new NextRequest(`${APP}/api/auth/${provider}?client_id=${CLIENT}&return_to=media`));
    expect(cookieFrom(res, `oauth_state_${provider}`).returnTo).toBe("media");
  });

  it("drops any other return value", async () => {
    const { GET } = await START[provider]();
    const res = await GET(
      new NextRequest(`${APP}/api/auth/${provider}?client_id=${CLIENT}&return_to=${encodeURIComponent("https://evil.example")}`),
    );
    expect(cookieFrom(res, `oauth_state_${provider}`).returnTo).toBeUndefined();
  });

  it("returns to step 2 once connected", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ status: "connected" }), { status: 200 })));
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "code=c1&state=s1", "media"));
    expect(res.headers.get("location")).toBe(`${APP}${mediaReturnPath(CLIENT, provider)}`);
    expect(res.headers.get("location")).toContain(`client=${CLIENT}&connected=${provider}`);
  });

  it("stays on Connections with the way back when the backend refuses", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 400 })));
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "code=c1&state=s1", "media"));
    const location = res.headers.get("location") ?? "";
    expect(location.startsWith(`${APP}/clients/${CLIENT}/connections?error=`)).toBe(true);
    expect(location.endsWith("&return_to=media")).toBe(true);
  });

  it("keeps the way back after a cancelled sign-in with a matching state", async () => {
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "error=access_denied&state=s1", "media"));
    expect(res.headers.get("location")).toMatch(/&return_to=media$/);
  });

  it("does not trust the return when the provider error has no state", async () => {
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "error=access_denied", "media"));
    expect(res.headers.get("location")).not.toContain("return_to");
  });

  it("keeps today's redirect without a return key", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ status: "connected" }), { status: 200 })));
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "code=c1&state=s1"));
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?success=${provider}`);
  });
});

describe("Meta page choice from Post my media", () => {
  it("opens the page picker on Connections with the way back", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              status: "page_selection_required",
              pages: [{ id: "p1", name: "Acme", has_instagram: true, instagram_username: "acme" }],
            }),
            { status: 200 },
          ),
      ),
    );
    const { GET } = await CALLBACK.meta();
    const res = await GET(callbackRequest("meta", "code=c1&state=s1", "media"));
    expect(res.headers.get("location")).toBe(`${APP}/clients/${CLIENT}/connections?meta_picker=1&return_to=media`);
  });
});
