/**
 * Batch 11 (s32): sign-ins return to where they started. `return_to=connections`
 * lands on the Client's Connections tab; `return_to=campaign` with a UUID
 * `campaign_id` lands on that Campaign page. The start routes for X, LinkedIn,
 * Meta, Threads and WordPress.com keep only fixed keys and a UUID id; a bad
 * campaign id falls back to the Connections tab. Never a free URL.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";

const CLIENT = "11111111-2222-4333-8444-555555555555";
const CAMPAIGN = "22222222-3333-4444-8555-666666666666";
const APP = "http://localhost:3000";
const TAB = `${APP}/clients/${CLIENT}?tab=connections`;
const PAGE = `${APP}/clients/${CLIENT}/connections`;

beforeEach(() => {
  vi.restoreAllMocks();
  process.env.APP_URL = APP;
  process.env.NEXT_PUBLIC_X_CLIENT_ID = "x-id";
  process.env.NEXT_PUBLIC_LINKEDIN_CLIENT_ID = "li-id";
  process.env.NEXT_PUBLIC_META_APP_ID = "meta-id";
  process.env.NEXT_PUBLIC_META_OAUTH_CONFIG_ID = "meta-config";
  process.env.NEXT_PUBLIC_THREADS_APP_ID = "threads-id";
  process.env.WP_COM_CLIENT_ID = "wpcom-id";
  // YouTube's address comes from the API; the others build theirs here.
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ authorize_url: "https://accounts.google.com/x" }))));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const START = {
  x: () => import("@/app/api/auth/x/route"),
  linkedin: () => import("@/app/api/auth/linkedin/route"),
  meta: () => import("@/app/api/auth/meta/route"),
  threads: () => import("@/app/api/auth/threads/route"),
  youtube: () => import("@/app/api/auth/youtube/route"),
  "wordpress-com": () => import("@/app/api/auth/wordpress-com/route"),
} as const;

const CALLBACK = {
  x: () => import("@/app/api/auth/x/callback/route"),
  linkedin: () => import("@/app/api/auth/linkedin/callback/route"),
  meta: () => import("@/app/api/auth/meta/callback/route"),
  threads: () => import("@/app/api/auth/threads/callback/route"),
  youtube: () => import("@/app/api/auth/youtube/callback/route"),
  "wordpress-com": () => import("@/app/api/auth/wordpress-com/callback/route"),
} as const;

const COOKIE = {
  x: "oauth_state_x",
  linkedin: "oauth_state_linkedin",
  meta: "oauth_state_meta",
  threads: "oauth_state_threads",
  youtube: "oauth_state_youtube",
  "wordpress-com": "oauth_state_wpcom",
} as const;

type Provider = keyof typeof START;
const PROVIDERS: Provider[] = ["x", "linkedin", "meta", "threads", "youtube", "wordpress-com"];

function cookieFrom(res: Response, name: string): Record<string, unknown> {
  const setCookie = res.headers.get("set-cookie") ?? "";
  const match = setCookie.match(new RegExp(`${name}=([^;]+)`));
  return JSON.parse(decodeURIComponent(match![1])) as Record<string, unknown>;
}

function startRequest(provider: Provider, query: string) {
  return new NextRequest(`${APP}/api/auth/${provider}?client_id=${CLIENT}&${query}`);
}

function callbackRequest(provider: Provider, query: string, fields: Record<string, string>) {
  const cookie = JSON.stringify({
    state: "s1",
    clientId: CLIENT,
    ...(provider === "x" ? { codeVerifier: "v" } : {}),
    ...fields,
  });
  return new NextRequest(`${APP}/api/auth/${provider}/callback?${query}`, {
    headers: { cookie: `${COOKIE[provider]}=${encodeURIComponent(cookie)}` },
  });
}

function connectedFetch() {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ status: "connected" }), { status: 200 })));
}

describe.each(PROVIDERS)("%s start route", (provider) => {
  it("keeps the Connections tab return", async () => {
    const { GET } = await START[provider]();
    const res = await GET(startRequest(provider, "return_to=connections"));
    expect(cookieFrom(res, COOKIE[provider]).returnTo).toBe("connections");
  });

  it("keeps the Campaign return with its UUID id", async () => {
    const { GET } = await START[provider]();
    const res = await GET(startRequest(provider, `return_to=campaign&campaign_id=${CAMPAIGN}`));
    const cookie = cookieFrom(res, COOKIE[provider]);
    expect(cookie.returnTo).toBe("campaign");
    expect(cookie.campaignId).toBe(CAMPAIGN);
  });

  it("turns a Campaign return with a bad id into the Connections tab", async () => {
    const { GET } = await START[provider]();
    const res = await GET(
      startRequest(provider, `return_to=campaign&campaign_id=${encodeURIComponent("https://evil.example")}`),
    );
    const cookie = cookieFrom(res, COOKIE[provider]);
    expect(cookie.returnTo).toBe("connections");
    expect(cookie.campaignId).toBeUndefined();
  });

  it("drops a free URL", async () => {
    const { GET } = await START[provider]();
    const res = await GET(startRequest(provider, `return_to=${encodeURIComponent("https://evil.example")}`));
    expect(cookieFrom(res, COOKIE[provider]).returnTo).toBeUndefined();
  });
});

describe("WordPress.com start route", () => {
  it("is not offered on Post my media, so drops that return", async () => {
    const { GET } = await START["wordpress-com"]();
    const res = await GET(startRequest("wordpress-com", "return_to=media"));
    expect(cookieFrom(res, COOKIE["wordpress-com"]).returnTo).toBeUndefined();
  });
});

describe.each(PROVIDERS)("%s callback", (provider) => {
  const success = provider === "wordpress-com" ? "wordpress-com" : provider;

  it("returns to the Connections tab once connected", async () => {
    connectedFetch();
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "code=c1&state=s1", { returnTo: "connections" }));
    expect(res.headers.get("location")).toBe(`${TAB}&success=${success}`);
  });

  it("returns to the Campaign page once connected", async () => {
    connectedFetch();
    const { GET } = await CALLBACK[provider]();
    const res = await GET(
      callbackRequest(provider, "code=c1&state=s1", { returnTo: "campaign", campaignId: CAMPAIGN }),
    );
    expect(res.headers.get("location")).toBe(`${APP}/campaigns/${CAMPAIGN}?connected=${provider}`);
  });

  it("lands on the Connections tab when the campaign id in the state is bad", async () => {
    connectedFetch();
    const { GET } = await CALLBACK[provider]();
    const res = await GET(
      callbackRequest(provider, "code=c1&state=s1", { returnTo: "campaign", campaignId: "/evil" }),
    );
    expect(res.headers.get("location")).toBe(`${TAB}&success=${success}`);
  });

  it("keeps the Campaign return on Connections when the backend refuses", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 400 })));
    const { GET } = await CALLBACK[provider]();
    const res = await GET(
      callbackRequest(provider, "code=c1&state=s1", { returnTo: "campaign", campaignId: CAMPAIGN }),
    );
    const location = res.headers.get("location") ?? "";
    expect(location.startsWith(`${PAGE}?error=`)).toBe(true);
    expect(location.endsWith(`&return_to=campaign&campaign_id=${CAMPAIGN}`)).toBe(true);
  });

  it("sends a cancelled sign-in with a matching state back to the Connections tab", async () => {
    const { GET } = await CALLBACK[provider]();
    const res = await GET(callbackRequest(provider, "error=access_denied&state=s1", { returnTo: "connections" }));
    expect(res.headers.get("location")?.startsWith(`${TAB}&error=`)).toBe(true);
  });

  it("does not trust the return when the provider error has no state", async () => {
    const { GET } = await CALLBACK[provider]();
    const res = await GET(
      callbackRequest(provider, "error=access_denied", { returnTo: "campaign", campaignId: CAMPAIGN }),
    );
    const location = res.headers.get("location") ?? "";
    expect(location.startsWith(`${PAGE}?error=`)).toBe(true);
    expect(location).not.toContain("campaign");
  });
});

describe("WordPress.com callback keeps onboarding", () => {
  it("returns to onboarding with success=wordpress", async () => {
    connectedFetch();
    const { GET } = await CALLBACK["wordpress-com"]();
    const res = await GET(callbackRequest("wordpress-com", "code=c1&state=s1", { returnTo: "onboarding" }));
    expect(res.headers.get("location")).toBe(`${APP}/onboarding?success=wordpress`);
  });

  it("keeps today's Connections page without a return", async () => {
    connectedFetch();
    const { GET } = await CALLBACK["wordpress-com"]();
    const res = await GET(callbackRequest("wordpress-com", "code=c1&state=s1", {}));
    expect(res.headers.get("location")).toBe(`${PAGE}?success=wordpress-com`);
  });
});

describe("Meta page choice", () => {
  function pickerFetch() {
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
  }

  it("opens the picker on the Connections tab for a tab return", async () => {
    pickerFetch();
    const { GET } = await CALLBACK.meta();
    const res = await GET(callbackRequest("meta", "code=c1&state=s1", { returnTo: "connections" }));
    expect(res.headers.get("location")).toBe(`${TAB}&meta_picker=1`);
  });

  it("opens the picker on Connections with the Campaign way back", async () => {
    pickerFetch();
    const { GET } = await CALLBACK.meta();
    const res = await GET(callbackRequest("meta", "code=c1&state=s1", { returnTo: "campaign", campaignId: CAMPAIGN }));
    expect(res.headers.get("location")).toBe(`${PAGE}?meta_picker=1&return_to=campaign&campaign_id=${CAMPAIGN}`);
  });
});
