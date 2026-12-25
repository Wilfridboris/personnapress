/**
 * The web server's side of the consent page (Story 35-5), for the route
 * handlers under `app/oauth`. The request's secret lives in a cookie no script
 * can read; the pages never see it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { BRAND_NAME } from "@/lib/brand";
import { CONNECT_APP_KEY, LOGIN_RETURN_COOKIE, REQUEST_SECONDS, loginReturnCookieOptions } from "@/lib/loginReturn";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const TIMEOUT_MS = 15_000;
/** An answer is three short fields. */
const MAX_BODY = 4096;

/** This browser's key to the request it opened, or why there is none. */
export const REQUEST_COOKIE = "oauth_request";
const NO_KEY = ["invalid", "expired", "unavailable"] as const;
export type NoKey = (typeof NO_KEY)[number];

const SECRET = /^[A-Za-z0-9_-]{43}$/;
export const isSecret = (value: unknown): value is string => typeof value === "string" && SECRET.test(value);

/** What the cookie holds: a key, or the state to show. Without a cookie the request is over. */
export function readCookie(request: NextRequest): { key: string } | { state: NoKey } {
  const value = request.cookies.get(REQUEST_COOKIE)?.value;
  if (isSecret(value)) return { key: value };
  return { state: NO_KEY.find((state) => state === value) ?? "expired" };
}

export function setRequestCookie(response: NextResponse, value: string): void {
  response.cookies.set(REQUEST_COOKIE, value, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    // Lax: the browser arrives here from the app's site.
    sameSite: "lax",
    maxAge: REQUEST_SECONDS,
    path: "/oauth",
  });
}

export function answer(body: unknown, status = 200): NextResponse {
  return NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

export const notFound = () => answer({ error: { code: "NOT_FOUND", message: "Not found." } }, 404);

/**
 * For someone an app sent here while this site has the feature off and the
 * server has it on. The rest of the site has no page for that. In the style of
 * the server's own pages (`_page` in backend/app/mcp/oauth.py).
 */
export function switchedOffPage(): NextResponse {
  const title = "AI apps cannot connect right now";
  return new NextResponse(
    `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title} | ${BRAND_NAME}</title>
<style>body{font:16px/1.5 system-ui,sans-serif;color:#1c1c1a;background:#fff;margin:0}
main{max-width:480px;margin:0 auto;padding:48px 16px}h1{font-size:24px;line-height:1.25;margin:32px 0 12px}
a{color:#1c1c1a}</style></head>
<body><main><strong>${BRAND_NAME}</strong><h1>${title}</h1><p>Try again later from your AI app.</p>
<p><a href="/">Go to ${BRAND_NAME}</a></p></main></body></html>`,
    { status: 404, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } },
  );
}

interface Call {
  key?: string;
  ticket?: string;
  /** Passes on who is signed in. */
  session?: boolean;
  /** Passes on the page the browser says it is on, as it is. The backend decides. */
  origin?: boolean;
  body?: string;
}

/** Ask the backend for this browser. Null when it gave no usable answer. */
export async function askBackend(
  request: NextRequest,
  method: "GET" | "POST",
  path: string,
  { key, ticket, session, origin, body }: Call,
): Promise<{ status: number; data: Record<string, unknown> } | null> {
  const headers: Record<string, string> = {};
  if (key) headers["X-OAuth-Key"] = key;
  if (ticket) headers["X-OAuth-Ticket"] = ticket;
  const cookie = session && request.cookies.get("session")?.value;
  // Encoded, so a value can never add a second cookie.
  if (cookie) headers.Cookie = `session=${encodeURIComponent(cookie)}`;
  const page = origin && request.headers.get("origin");
  if (page) headers.Origin = page;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  try {
    const response = await fetch(`${BACKEND_URL}/api/v1/oauth/${path}`, {
      method,
      headers,
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const data: unknown = await response.json();
    return data && typeof data === "object" ? { status: response.status, data: data as Record<string, unknown> } : null;
  } catch {
    return null;
  }
}

/** Allow or Cancel: the browser's answer, passed on with the key it cannot see. */
export async function passDecision(request: NextRequest, path: "allow" | "cancel"): Promise<NextResponse> {
  const cookie = readCookie(request);
  if ("state" in cookie) {
    return answer(
      cookie.state === "invalid"
        ? { error: { code: "REQUEST_NOT_VALID", message: "This request is not valid." } }
        : { error: { code: "REQUEST_EXPIRED", message: "This request has expired." } },
      cookie.state === "invalid" ? 404 : 410,
    );
  }
  const body = await request.text();
  if (body.length > MAX_BODY) return answer({ error: { code: "BAD_REQUEST", message: "Try again." } }, 400);
  const reply = await askBackend(request, "POST", path, { key: cookie.key, session: true, origin: true, body });
  return reply ? answer(reply.data, reply.status) : answer({ error: { code: "NO_ANSWER", message: "Try again." } }, 502);
}

/**
 * Someone who still has to verify an email or set up comes back here after
 * onboarding, when there may still be time. Anyone else has arrived.
 */
export function keepReturn(
  request: NextRequest,
  response: NextResponse,
  { state, expires_in }: { state?: unknown; expires_in?: unknown },
): NextResponse {
  if (state === "verify_email" || state === "finish_setup") {
    const left = typeof expires_in === "number" ? expires_in : REQUEST_SECONDS;
    response.cookies.set(LOGIN_RETURN_COOKIE, CONNECT_APP_KEY, loginReturnCookieOptions(left, CONNECT_APP_KEY));
  } else if (request.cookies.get(LOGIN_RETURN_COOKIE)?.value === CONNECT_APP_KEY) {
    response.cookies.delete(LOGIN_RETURN_COOKIE);
  }
  return response;
}
