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
