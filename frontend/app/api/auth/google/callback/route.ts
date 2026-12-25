import { type NextRequest, NextResponse } from "next/server";
import {
  GOOGLE_FAILED,
  LOGIN_RETURN_COOKIE,
  SIGN_UP_SECONDS,
  knownReturnKey,
  loginReturnCookieOptions,
  loginReturnPath,
  withLoginReturn,
} from "@/lib/loginReturn";

const GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token";
const GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const APP_URL = process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000";

const ALLOWED_REDIRECT_PATHS = new Set(["/onboarding", "/dashboard"]);

function safeRedirectPath(path: string | undefined | null): string {
  if (path && ALLOWED_REDIRECT_PATHS.has(path)) return path;
  return "/onboarding";
}

/**
 * Back to where the person came from. Someone signing in again is still signed
 * in: the proxy would turn /register into the Dashboard, without a word.
 */
function failed(request: NextRequest): NextResponse {
  const key = request.cookies.get(LOGIN_RETURN_COOKIE)?.value;
  const url = new URL(loginReturnPath(key) ? withLoginReturn("/login", key) : "/register", APP_URL);
  url.searchParams.set("error", GOOGLE_FAILED);
  const response = NextResponse.redirect(url);
  if (key !== undefined) response.cookies.delete(LOGIN_RETURN_COOKIE);
  return response;
}

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const state = searchParams.get("state");
  const storedState = request.cookies.get("oauth_state")?.value;

  if (!code || !state || !storedState || state !== storedState) {
    return failed(request);
  }

  try {
    const tokenRes = await fetch(GOOGLE_TOKEN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        code,
        client_id: process.env.GOOGLE_CLIENT_ID ?? "",
        client_secret: process.env.GOOGLE_CLIENT_SECRET ?? "",
        redirect_uri: `${APP_URL}/api/auth/google/callback`,
        grant_type: "authorization_code",
      }),
    });

    if (!tokenRes.ok) {
      return failed(request);
    }

    const tokenData = await tokenRes.json();
    const accessToken: string = tokenData.access_token;
    // Signed by Google: the one thing the API believes about who this is.
    const idToken: unknown = tokenData.id_token;
    if (typeof idToken !== "string" || idToken === "") {
      return failed(request);
    }

    const userRes = await fetch(GOOGLE_USERINFO_URL, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });

    if (!userRes.ok) {
      return failed(request);
    }

    const profile = await userRes.json();

    const backendRes = await fetch(`${BACKEND_URL}/api/v1/auth/google`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id_token: idToken,
        // Only for an API that is still on the release before the ID token check.
        google_sub: profile.sub,
        email: profile.email,
        email_verified: profile.email_verified ?? false,
      }),
    });

    if (!backendRes.ok) {
      return failed(request);
    }

    const setCookieHeader = backendRes.headers.get("set-cookie");
    const signedInPath = safeRedirectPath((await backendRes.json()).redirect_url);
    // Onboarding comes first; only the Dashboard gives way to the return path.
    const returnKey = knownReturnKey(request.cookies.get(LOGIN_RETURN_COOKIE)?.value);
    const redirectPath = (signedInPath === "/dashboard" && loginReturnPath(returnKey)) || signedInPath;

    const response = NextResponse.redirect(`${APP_URL}${redirectPath}`);
    response.cookies.delete("oauth_state");
    if (returnKey && signedInPath === "/onboarding") {
      response.cookies.set(LOGIN_RETURN_COOKIE, returnKey, loginReturnCookieOptions(SIGN_UP_SECONDS, returnKey));
    } else {
      response.cookies.delete(LOGIN_RETURN_COOKIE);
    }
    // Last: `cookies.set` and `cookies.delete` rewrite the header and would drop the session.
    if (setCookieHeader) {
      response.headers.append("set-cookie", setCookieHeader);
    }
    return response;
  } catch {
    return failed(request);
  }
}
