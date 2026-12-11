import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";
import { oauthCallbackTargets, parseOAuthReturnTo, parseOAuthStateCookie } from "@/lib/oauthState";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_threads");
  return res;
}

type ThreadsOAuthState = { state: string; clientId: string; returnTo?: string };

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const state = searchParams.get("state");
  const error = searchParams.get("error");
  const errorDescription = searchParams.get("error_description");

  // A cookie that is missing, malformed or without a valid client counts as missing.
  const oauthState = parseOAuthStateCookie(request.cookies.get("oauth_state_threads")?.value) as ThreadsOAuthState | null;

  // Without a usable cookie there is no proof of which client this sign-in was
  // for: every outcome goes to the fixed notice on /clients, with no provider text.
  if (!oauthState) return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));

  const connectionsUrl = `${APP_URL}/clients/${oauthState.clientId}/connections`;

  // A provider error that carries a state must match the cookie; one without a
  // state (some providers omit it) keeps the provider text on the client's page.
  if (error && state !== null && state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  if (error) {
    // A cancelled sign-in started from "Post my media" keeps its way back, but only
    // when the provider echoed the state (otherwise the cookie is not proven).
    const keepMediaReturn = state === oauthState.state && parseOAuthReturnTo(oauthState.returnTo) === "media";
    return clearCookieRedirect(
      `${connectionsUrl}?error=${encodeURIComponent(`Threads authorization failed: ${plainProviderError(errorDescription ?? error)}. Try connecting again.`)}${keepMediaReturn ? "&return_to=media" : ""}`
    );
  }

  if (state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  // State validated: the cookie is trusted; its return key picks the redirect targets
  // ("Post my media" step 2, or the Connections page).
  const { successUrl, errorUrl } = oauthCallbackTargets(APP_URL, oauthState.clientId, oauthState.returnTo, "threads");

  if (!code) {
    return clearCookieRedirect(errorUrl("No authorization code received from Threads. Try connecting again."));
  }

  try {
    const backendResp = await fetch(
      `${BACKEND_URL}/api/v1/clients/${oauthState.clientId}/connections/threads/callback`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Cookie: request.headers.get("cookie") ?? "",
        },
        body: JSON.stringify({ code }),
      }
    );

    if (!backendResp.ok) {
      const err = await backendResp.json().catch(() => ({})) as { detail?: { error?: { message?: string } } };
      return clearCookieRedirect(errorUrl(err?.detail?.error?.message ?? "Threads connection failed. Try again."));
    }
  } catch {
    return clearCookieRedirect(errorUrl("Threads connection failed. Try again."));
  }

  return clearCookieRedirect(successUrl);
}
