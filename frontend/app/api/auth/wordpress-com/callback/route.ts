import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";
import {
  oauthCallbackTargets,
  oauthProviderErrorUrl,
  parseOAuthReturnTo,
  parseOAuthStateCookie,
} from "@/lib/oauthState";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_wpcom");
  return res;
}

type WpComOAuthState = { state: string; clientId: string; returnTo?: string; campaignId?: string };

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const state = searchParams.get("state");
  const error = searchParams.get("error");

  // A cookie that is missing, malformed or without a valid client counts as missing.
  const oauthState = parseOAuthStateCookie(request.cookies.get("oauth_state_wpcom")?.value) as WpComOAuthState | null;

  // Without a usable cookie there is no proof of which client this sign-in was
  // for: every outcome goes to the fixed notice on /clients, with no provider text.
  if (!oauthState) return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));

  // Handle OAuth provider error before state check; returnTo is not yet validated
  // A provider error that carries a state must match the cookie; one without a
  // state (some providers omit it) keeps the provider text on the client's page.
  if (error && state !== null && state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  if (error) {
    // A cancelled sign-in keeps its way back (a Campaign page or the Connections
    // tab) only when the provider echoed the state.
    return clearCookieRedirect(
      oauthProviderErrorUrl(
        APP_URL,
        oauthState,
        state === oauthState.state,
        `WordPress.com authorization failed: ${plainProviderError(error)}. Try connecting again.`,
      ),
    );
  }

  if (state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  // State validated: clientId and the return from the cookie are trusted.
  // Onboarding reads `success=wordpress`; every other return reads the provider
  // name (Connections tab or page, or a Campaign page).
  const isOnboarding = parseOAuthReturnTo(oauthState.returnTo) === "onboarding";
  const targets = oauthCallbackTargets(
    APP_URL,
    oauthState.clientId,
    oauthState.returnTo,
    "wordpress-com",
    oauthState.campaignId,
  );
  const successUrl = isOnboarding ? `${APP_URL}/onboarding?success=wordpress` : targets.successUrl;
  const errorUrl = targets.errorUrl;

  // Guard missing code (WP.com redirected without code and without error)
  if (!code) {
    return clearCookieRedirect(
      errorUrl("WordPress.com authorization failed: no authorization code received. Try connecting again.")
    );
  }

  try {
    const backendResp = await fetch(
      `${BACKEND_URL}/api/v1/clients/${oauthState.clientId}/connections/wordpress-com/callback`,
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
      const err = await backendResp.json().catch(() => ({})) as { error?: { message?: string } };
      return clearCookieRedirect(
        errorUrl(err?.error?.message ?? "WordPress.com connection failed. Try again.")
      );
    }
  } catch {
    return clearCookieRedirect(
      errorUrl("WordPress.com connection failed. Try again.")
    );
  }

  return clearCookieRedirect(successUrl);
}
