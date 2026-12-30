import { YOUTUBE_CONNECTED, YOUTUBE_SETUP_PARAM, type YouTubeSetup } from "@/lib/youtube";

/**
 * Reads a connection callback's state cookie. The cookie is the only proof of
 * which client a sign-in was for, so anything that is not a JSON object with a
 * non-empty `state` and a UUID `clientId` counts as missing.
 */
export const CLIENT_ID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type OAuthStateCookie = { state: string; clientId: string } & Record<string, unknown>;

export function parseOAuthStateCookie(raw: string | undefined | null): OAuthStateCookie | null {
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  const { state, clientId } = parsed as Record<string, unknown>;
  if (typeof state !== "string" || state.length === 0) return null;
  if (typeof clientId !== "string" || !CLIENT_ID_RE.test(clientId)) return null;
  return parsed as OAuthStateCookie;
}

/**
 * Where a connection sign-in returns to, as a fixed key (never a URL). The OAuth
 * start routes keep only a known key in the state cookie; anything else keeps
 * today's behaviour (back to the Client's Connections page).
 * - "onboarding": the onboarding flow.
 * - "media": "Post my media" step 2.
 * - "connections": the Client's Connections tab (`/clients/{id}?tab=connections`).
 * - "campaign": a Campaign page, with a UUID campaign id kept beside it.
 */
export type OAuthReturnTo = "onboarding" | "media" | "connections" | "campaign";

const RETURN_KEYS: ReadonlySet<string> = new Set<OAuthReturnTo>(["onboarding", "media", "connections", "campaign"]);

/** The return key from a `return_to` query value or a cookie field, or undefined when unknown. */
export function parseOAuthReturnTo(raw: unknown): OAuthReturnTo | undefined {
  return typeof raw === "string" && RETURN_KEYS.has(raw) ? (raw as OAuthReturnTo) : undefined;
}

/** A campaign id only when it is a UUID; anything else is undefined. */
export function parseCampaignId(raw: unknown): string | undefined {
  return typeof raw === "string" && CLIENT_ID_RE.test(raw) ? raw : undefined;
}

/**
 * The return fields a start route keeps in its state cookie, from the
 * `return_to` and `campaign_id` query values. Only known keys are kept (and only
 * those in `allowed`, when given). A Campaign return without a usable id
 * becomes a return to the Connections tab.
 */
export function oauthReturnCookieFields(
  rawReturnTo: unknown,
  rawCampaignId: unknown,
  allowed?: ReadonlySet<OAuthReturnTo>,
): { returnTo?: OAuthReturnTo; campaignId?: string } {
  const key = parseOAuthReturnTo(rawReturnTo);
  if (!key || (allowed && !allowed.has(key))) return {};
  if (key === "campaign") {
    const campaignId = parseCampaignId(rawCampaignId);
    return campaignId ? { returnTo: "campaign", campaignId } : { returnTo: "connections" };
  }
  return { returnTo: key };
}

/** "Post my media" step 2, where a sign-in started from that step comes back to. */
export const MEDIA_RETURN_PATH = "/campaigns/new/media?step=2";

/** Sign-in providers whose return says what was connected on step 2. */
export const CONNECTED_PROVIDERS: ReadonlySet<string> = new Set(["x", "linkedin", "meta", "threads", "youtube"]);

/**
 * Step 2 for one Client (`client`, from the validated state cookie, so the page
 * can tell when the active Client differs), with the provider just connected.
 */
export function mediaReturnPath(clientId: string, connected?: string): string {
  const params = new URLSearchParams({ step: "2", client: clientId });
  if (connected && CONNECTED_PROVIDERS.has(connected)) params.set("connected", connected);
  return `/campaigns/new/media?${params.toString()}`;
}

/** The platforms whose sign-in can return to "Post my media". */
export const MEDIA_RETURN_PLATFORMS: ReadonlySet<string> = new Set(["x", "linkedin", "meta", "threads", "youtube"]);

/** The platforms whose sign-in can return to the Connections tab or a Campaign page. */
export const RETURN_PLATFORMS: ReadonlySet<string> = new Set([
  "x",
  "linkedin",
  "meta",
  "threads",
  "youtube",
  "wordpress-com",
]);

/** The Client's Connections tab. */
export function connectionsTabPath(clientId: string): string {
  return `/clients/${encodeURIComponent(clientId)}?tab=connections`;
}

/**
 * What a Campaign page says after a sign-in that started there:
 * `connected` names the provider ("linkedin" reads "LinkedIn is connected.").
 */
const CONNECTED_TOAST_NAMES: Record<string, string> = {
  x: "X",
  linkedin: "LinkedIn",
  meta: "Facebook and Instagram",
  threads: "Threads",
  youtube: "YouTube",
  "wordpress-com": "WordPress.com",
};

/** A Campaign page, saying which provider was just connected when known. */
export function campaignPath(campaignId: string, connected?: string): string {
  const base = `/campaigns/${encodeURIComponent(campaignId)}`;
  return connected && Object.hasOwn(CONNECTED_TOAST_NAMES, connected) ? `${base}?connected=${connected}` : base;
}

/** The toast for a `connected` value on a Campaign page, or null when unknown. */
export function connectedToastMessage(connected: string | null | undefined): string | null {
  const name = connected && Object.hasOwn(CONNECTED_TOAST_NAMES, connected) ? CONNECTED_TOAST_NAMES[connected] : undefined;
  if (!name) return null;
  if (connected === "youtube") return YOUTUBE_CONNECTED;
  return name.includes(" and ") ? `${name} are connected.` : `${name} is connected.`;
}

function campaignReturnQuery(campaignId: string): string {
  return `return_to=campaign&campaign_id=${encodeURIComponent(campaignId)}`;
}

/**
 * The Connections page, carrying the way back when the visit started from
 * "Post my media" (`media`) or a Campaign page (`campaign` with its id).
 */
export function connectionsHref(clientId: string, returnTo?: OAuthReturnTo, campaignId?: string): string {
  const base = `/clients/${encodeURIComponent(clientId)}/connections`;
  if (returnTo === "media") return `${base}?return_to=media`;
  const id = returnTo === "campaign" ? parseCampaignId(campaignId) : undefined;
  return id ? `${base}?${campaignReturnQuery(id)}` : base;
}

/**
 * The OAuth start link for a platform (`x`, `linkedin`, `meta`, `threads`, ...).
 * The return is added only for the platforms whose callback honours it:
 * `media` for X, LinkedIn, Meta, Threads and YouTube; `connections` and `campaign` (with
 * a UUID campaign id) also for WordPress.com.
 */
export function oauthStartHref(
  provider: string,
  clientId: string,
  returnTo?: OAuthReturnTo,
  campaignId?: string,
): string {
  const base = `/api/auth/${provider}?client_id=${encodeURIComponent(clientId)}`;
  if (returnTo === "media") return MEDIA_RETURN_PLATFORMS.has(provider) ? `${base}&return_to=media` : base;
  if (!RETURN_PLATFORMS.has(provider)) return base;
  if (returnTo === "connections") return `${base}&return_to=connections`;
  if (returnTo === "campaign") {
    const id = parseCampaignId(campaignId);
    return id ? `${base}&${campaignReturnQuery(id)}` : `${base}&return_to=connections`;
  }
  return base;
}

/**
 * Where a callback sends the browser, given the trusted cookie. A media return
 * goes back to step 2 on success; a Campaign return goes back to that Campaign
 * page. Their failures stay on Connections (keeping the return so a retry still
 * comes back) with the error. A Connections tab return (or a Campaign return
 * whose id is not a UUID) lands on the tab either way.
 */
export function oauthCallbackTargets(
  appUrl: string,
  clientId: string,
  returnTo: unknown,
  provider: string,
  campaignId?: unknown,
): { successUrl: string; errorUrl: (message: string) => string } {
  const key = parseOAuthReturnTo(returnTo);
  const connectionsUrl = `${appUrl}/clients/${clientId}/connections`;
  if (key === "onboarding") {
    const base = `${appUrl}/onboarding`;
    return { successUrl: `${base}?success=${provider}`, errorUrl: (m) => `${base}?error=${encodeURIComponent(m)}` };
  }
  if (key === "media") {
    return {
      successUrl: `${appUrl}${mediaReturnPath(clientId, provider)}`,
      errorUrl: (m) => `${connectionsUrl}?error=${encodeURIComponent(m)}&return_to=media`,
    };
  }
  const id = key === "campaign" ? parseCampaignId(campaignId) : undefined;
  if (id) {
    return {
      successUrl: `${appUrl}${campaignPath(id, provider)}`,
      errorUrl: (m) => `${connectionsUrl}?error=${encodeURIComponent(m)}&${campaignReturnQuery(id)}`,
    };
  }
  if (key === "connections" || key === "campaign") {
    const tab = `${appUrl}${connectionsTabPath(clientId)}`;
    return {
      successUrl: `${tab}&success=${provider}`,
      errorUrl: (m) => `${tab}&error=${encodeURIComponent(m)}`,
    };
  }
  return {
    successUrl: `${connectionsUrl}?success=${provider}`,
    errorUrl: (m) => `${connectionsUrl}?error=${encodeURIComponent(m)}`,
  };
}

/**
 * Where a provider error (a cancelled or refused sign-in) goes. The return is
 * only trusted when the provider echoed the state; otherwise, and for
 * onboarding, today's Connections page. Media and Campaign returns keep their
 * way back on Connections; a Connections tab return goes to the tab.
 */
export function oauthProviderErrorUrl(
  appUrl: string,
  cookie: { clientId: string; returnTo?: unknown; campaignId?: unknown },
  stateEchoed: boolean,
  message: string,
): string {
  const connectionsUrl = `${appUrl}/clients/${cookie.clientId}/connections`;
  const plain = `${connectionsUrl}?error=${encodeURIComponent(message)}`;
  if (!stateEchoed) return plain;
  const key = parseOAuthReturnTo(cookie.returnTo);
  if (key === "onboarding" || key === undefined) return plain;
  return oauthCallbackTargets(appUrl, cookie.clientId, key, "", cookie.campaignId).errorUrl(message);
}

/**
 * The Connections page with something left to do there (`query`). That
 * component then carries the return on.
 */
function connectionsSetupUrl(
  appUrl: string,
  clientId: string,
  query: string,
  returnTo: unknown,
  campaignId?: unknown,
): string {
  const key = parseOAuthReturnTo(returnTo);
  const connectionsUrl = `${appUrl}/clients/${clientId}/connections`;
  if (key === "media") return `${connectionsUrl}?${query}&return_to=media`;
  const id = key === "campaign" ? parseCampaignId(campaignId) : undefined;
  if (id) return `${connectionsUrl}?${query}&${campaignReturnQuery(id)}`;
  if (key === "connections" || key === "campaign") return `${appUrl}${connectionsTabPath(clientId)}&${query}`;
  return `${connectionsUrl}?${query}`;
}

/** Where the Meta callback opens the Facebook Page picker. */
export function oauthPagePickerUrl(
  appUrl: string,
  clientId: string,
  returnTo: unknown,
  campaignId?: unknown,
): string {
  return connectionsSetupUrl(appUrl, clientId, "meta_picker=1", returnTo, campaignId);
}

/** Where the YouTube callback asks about the channel, or says what is still missing. */
export function youtubeSetupUrl(
  appUrl: string,
  clientId: string,
  setup: YouTubeSetup,
  returnTo: unknown,
  campaignId?: unknown,
): string {
  return connectionsSetupUrl(appUrl, clientId, `${YOUTUBE_SETUP_PARAM}=${setup}`, returnTo, campaignId);
}
