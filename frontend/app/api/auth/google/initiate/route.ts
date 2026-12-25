import { type NextRequest, NextResponse } from "next/server";
import {
  LOGIN_RETURN_COOKIE,
  LOGIN_RETURN_PARAM,
  SIGN_IN_SECONDS,
  knownReturnKey,
  loginReturnCookieOptions,
} from "@/lib/loginReturn";

const APP_URL = process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000";

export async function GET(request: NextRequest) {
  const state = crypto.randomUUID();

  const params = new URLSearchParams({
    client_id: process.env.GOOGLE_CLIENT_ID ?? "",
    redirect_uri: `${APP_URL}/api/auth/google/callback`,
    response_type: "code",
    scope: "openid email profile",
    access_type: "offline",
    prompt: "select_account",
    state,
  });

  const response = NextResponse.redirect(
    `https://accounts.google.com/o/oauth2/v2/auth?${params}`
  );

  response.cookies.set("oauth_state", state, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    maxAge: 600,
    path: "/",
  });

  // Set or cleared on every start, so an abandoned sign-in never redirects a later one.
  const returnKey = knownReturnKey(request.nextUrl.searchParams.get(LOGIN_RETURN_PARAM));
  if (returnKey) {
    response.cookies.set(LOGIN_RETURN_COOKIE, returnKey, loginReturnCookieOptions(SIGN_IN_SECONDS, returnKey));
  } else {
    response.cookies.delete(LOGIN_RETURN_COOKIE);
  }

  return response;
}
