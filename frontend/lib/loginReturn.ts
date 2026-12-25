import { AI_AGENTS_HREF, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { AI_APP_IDS, type AiAppId } from "@/lib/aiAppIds";

const AI_AGENTS_KEY = "ai-agents";
/** Back to the app that waits for an answer (35-5). The request itself is in a cookie of its own. */
export const CONNECT_APP_KEY = "connect-app";
export const CONSENT_HREF = "/oauth/consent";

/**
 * Where signing in may lead besides the Dashboard. The address carries a key,
 * never a path, so a crafted link cannot send anyone to another place. Each
 * AI app has a key of its own, so its `?app=` survives the sign-in.
 */
const LOGIN_RETURNS: Record<string, string> = {
  [AI_AGENTS_KEY]: AI_AGENTS_HREF,
  [CONNECT_APP_KEY]: CONSENT_HREF,
  ...Object.fromEntries(AI_APP_IDS.map((id) => [`${AI_AGENTS_KEY}-${id}`, `${AI_AGENTS_HREF}?app=${id}`])),
};

export const LOGIN_RETURN_PARAM = "next";
/** Holds the key while Google signs the person in, and from sign-up to the end of onboarding. */
export const LOGIN_RETURN_COOKIE = "login_return";
/** `?error=` value when signing in with Google did not finish. */
export const GOOGLE_FAILED = "oauth_failed";

/** Long enough for Google's own pages. */
export const SIGN_IN_SECONDS = 10 * 60;
/** Long enough to verify an email address and finish onboarding. */
export const SIGN_UP_SECONDS = 2 * 60 * 60;

/** As long as an app's request to sign in lives. Keep it equal to REQUEST_LIFETIME in backend/app/db/repositories/oauth.py. */
export const REQUEST_SECONDS = 10 * 60;

/**
 * Cookie options for the key. Only the server reads it. The way back to an
 * app's request lasts no longer than a request does: after that it would end
 * someone's sign-up on "This request has expired".
 */
export function loginReturnCookieOptions(maxAge: number, key?: string) {
  return {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    maxAge: key === CONNECT_APP_KEY ? Math.min(maxAge, REQUEST_SECONDS) : maxAge,
    path: "/",
  } as const;
}

/** The fixed path a key stands for, or null for anything else and while that page is switched off. */
export function loginReturnPath(key: unknown): string | null {
  if (!aiAgentsEnabled()) return null;
  return typeof key === "string" && Object.hasOwn(LOGIN_RETURNS, key) ? LOGIN_RETURNS[key] : null;
}

/** `key` when it stands for a page, else undefined: for a value from an address or a cookie. */
export function knownReturnKey(key: unknown): string | undefined {
  return loginReturnPath(key) ? (key as string) : undefined;
}

/** `path` with the key on it when the key is valid, else `path` as it is. */
export function withLoginReturn(path: string, key: string | undefined): string {
  return key && loginReturnPath(key) ? `${path}?${LOGIN_RETURN_PARAM}=${key}` : path;
}

/** The key that leads back to an address, if it has one. `app` is its `?app=`. */
export function returnKeyFor(pathname: string, app?: string | null): string | undefined {
  if (pathname !== AI_AGENTS_HREF || !aiAgentsEnabled()) return undefined;
  return knownReturnKey(`${AI_AGENTS_KEY}-${app}`) ?? AI_AGENTS_KEY;
}

/** Where someone without a session goes from an address: back to it afterwards, if it has a key. */
export function loginHrefFor(pathname: string, app?: string | null): string {
  return withLoginReturn("/login", returnKeyFor(pathname, app));
}

/** Signs in again, then comes back to the AI agents page, with this app's steps open when there is one. */
export function signInAgainHref(app: AiAppId | null): string {
  return `/login?${LOGIN_RETURN_PARAM}=${app ? `${AI_AGENTS_KEY}-${app}` : AI_AGENTS_KEY}`;
}
