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
 */
export type OAuthReturnTo = "onboarding" | "media";

const RETURN_KEYS: ReadonlySet<string> = new Set<OAuthReturnTo>(["onboarding", "media"]);

/** The return key from a `return_to` query value or a cookie field, or undefined when unknown. */
export function parseOAuthReturnTo(raw: unknown): OAuthReturnTo | undefined {
  return typeof raw === "string" && RETURN_KEYS.has(raw) ? (raw as OAuthReturnTo) : undefined;
}

/** "Post my media" step 2, where a sign-in started from that step comes back to. */
export const MEDIA_RETURN_PATH = "/campaigns/new/media?step=2";

/** Sign-in providers whose return says what was connected on step 2. */
export const CONNECTED_PROVIDERS: ReadonlySet<string> = new Set(["x", "linkedin", "meta", "threads"]);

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
export const MEDIA_RETURN_PLATFORMS: ReadonlySet<string> = new Set(["x", "linkedin", "meta", "threads"]);

/** The Connections page, carrying `return_to=media` when the visit started from "Post my media". */
export function connectionsHref(clientId: string, returnTo?: OAuthReturnTo): string {
  const base = `/clients/${encodeURIComponent(clientId)}/connections`;
  return returnTo === "media" ? `${base}?return_to=media` : base;
}

/**
 * The OAuth start link for a platform (`x`, `linkedin`, `meta`, `threads`, ...).
 * `return_to=media` is added only for the platforms whose callback honours it.
 */
export function oauthStartHref(provider: string, clientId: string, returnTo?: OAuthReturnTo): string {
  const base = `/api/auth/${provider}?client_id=${encodeURIComponent(clientId)}`;
  return returnTo === "media" && MEDIA_RETURN_PLATFORMS.has(provider) ? `${base}&return_to=media` : base;
}

/**
 * Where a callback sends the browser, given the trusted cookie. A media return
 * goes back to step 2 on success; failures stay on Connections (keeping the
 * media return so a retry still comes back) with the error.
 */
export function oauthCallbackTargets(
  appUrl: string,
  clientId: string,
  returnTo: unknown,
  provider: string,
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
  return {
    successUrl: `${connectionsUrl}?success=${provider}`,
    errorUrl: (m) => `${connectionsUrl}?error=${encodeURIComponent(m)}`,
  };
}
