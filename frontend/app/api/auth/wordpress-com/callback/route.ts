import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";
import { parseOAuthStateCookie } from "@/lib/oauthState";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_wpcom");
  return res;
}

type WpComOAuthState = { state: string; clientId: string; returnTo?: string };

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
    return clearCookieRedirect(
      `${APP_URL}/clients/${oauthState.clientId}/connections?error=${encodeURIComponent(`WordPress.com authorization failed: ${plainProviderError(error)}. Try connecting again.`)}`
    );
  }

  if (state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  // State validated — clientId and returnTo from cookie are trusted
  const connectionsUrl = `${APP_URL}/clients/${oauthState.clientId}/connections`;
  const isOnboarding = oauthState.returnTo === "onboarding";
  const successUrl = isOnboarding ? `${APP_URL}/onboarding?success=wordpress` : `${connectionsUrl}?success=wordpress-com`;
  const errorBase = isOnboarding ? `${APP_URL}/onboarding` : connectionsUrl;

  // Guard missing code (WP.com redirected without code and without error)
  if (!code) {
    return clearCookieRedirect(
      `${errorBase}?error=${encodeURIComponent("WordPress.com authorization failed: no authorization code received. Try connecting again.")}`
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
        `${errorBase}?error=${encodeURIComponent(err?.error?.message ?? "WordPress.com connection failed. Try again.")}`
      );
    }
  } catch {
    return clearCookieRedirect(
      `${errorBase}?error=${encodeURIComponent("WordPress.com connection failed. Try again.")}`
    );
  }

  return clearCookieRedirect(successUrl);
}
