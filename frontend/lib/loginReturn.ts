import { AI_AGENTS_HREF, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";

/**
 * Where signing in may lead besides the Dashboard. The address carries a key,
 * never a path, so a crafted link cannot send anyone to another place.
 */
const LOGIN_RETURNS: Record<string, string> = {
  "ai-agents": AI_AGENTS_HREF,
};

export const LOGIN_RETURN_PARAM = "next";
/** Holds the key while Google signs the person in. */
export const LOGIN_RETURN_COOKIE = "login_return";
/** `?error=` value when signing in with Google did not finish. */
export const GOOGLE_FAILED = "oauth_failed";

/** The fixed path a key stands for, or null for anything else and while that page is switched off. */
export function loginReturnPath(key: unknown): string | null {
  if (!aiAgentsEnabled()) return null;
  return typeof key === "string" && Object.hasOwn(LOGIN_RETURNS, key) ? LOGIN_RETURNS[key] : null;
}

/** `path` with the key on it when the key is valid, else `path` as it is. */
export function withLoginReturn(path: string, key: string | undefined): string {
  return key && loginReturnPath(key) ? `${path}?${LOGIN_RETURN_PARAM}=${key}` : path;
}

/** Where someone without a session goes from `pathname`: back to it afterwards, if it has a key. */
export function loginHrefFor(pathname: string): string {
  const key = Object.keys(LOGIN_RETURNS).find((k) => loginReturnPath(k) === pathname);
  return withLoginReturn("/login", key);
}

/** Signs in again, then comes back to the AI agents page. */
export const SIGN_IN_AGAIN_HREF = `/login?${LOGIN_RETURN_PARAM}=ai-agents`;
