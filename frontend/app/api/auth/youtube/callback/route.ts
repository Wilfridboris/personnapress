import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";
import { oauthCallbackTargets, oauthProviderErrorUrl, parseOAuthStateCookie, youtubeSetupUrl } from "@/lib/oauthState";
import { YOUTUBE_CANCELLED, YOUTUBE_FAILED, YOUTUBE_NO_CODE } from "@/lib/youtube";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_youtube");
  return res;
}

type YouTubeConnected = { can_upload?: boolean; ask_made_for_kids?: boolean; channel_changed?: boolean };
type YouTubeAnswer = YouTubeConnected & { detail?: { error?: { code?: string; message?: string } } };

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const state = searchParams.get("state");
  const error = searchParams.get("error");

  // Without a usable cookie there is no proof of which client this sign-in was
  // for: every outcome goes to the fixed notice on /clients, with no provider text.
  const oauthState = parseOAuthStateCookie(request.cookies.get("oauth_state_youtube")?.value);
  if (!oauthState) return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));

  if (error && (state === null || state === oauthState.state)) {
    const reason = plainProviderError(error).replaceAll("_", " ");
    const message =
      error === "access_denied" ? YOUTUBE_CANCELLED : `Google refused the connection: ${reason}. Try connecting again.`;
    return clearCookieRedirect(oauthProviderErrorUrl(APP_URL, oauthState, state !== null, message));
  }
  if (state !== oauthState.state) return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));

  // State validated: the cookie is trusted; its return key picks the redirect targets.
  const { clientId, codeVerifier, returnTo, campaignId } = oauthState;
  const { successUrl, errorUrl } = oauthCallbackTargets(APP_URL, clientId, returnTo, "youtube", campaignId);
  if (!code) return clearCookieRedirect(errorUrl(YOUTUBE_NO_CODE));

  let connected: YouTubeConnected;
  try {
    const session = request.cookies.get("session")?.value;
    const res = await fetch(`${BACKEND_URL}/api/v1/clients/${clientId}/connections/youtube/callback`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { Cookie: `session=${session}` } : {}) },
      body: JSON.stringify({ code, code_verifier: codeVerifier }),
    });
    const body = (await res.json().catch(() => null)) as YouTubeAnswer | null;
    if (!res.ok) {
      const refusal = body?.detail?.error;
      // Only the sentences written for this page; anything else (a lost session, a bug) gets the general one.
      return clearCookieRedirect(
        errorUrl(refusal?.code?.startsWith("YOUTUBE_") && refusal.message ? refusal.message : YOUTUBE_FAILED),
      );
    }
    // An answer nobody can read says nothing about a channel.
    if (body === null || typeof body !== "object") return clearCookieRedirect(errorUrl(YOUTUBE_FAILED));
    connected = body;
  } catch {
    return clearCookieRedirect(errorUrl(YOUTUBE_FAILED));
  }

  if (connected.can_upload === false) {
    const setup = connected.channel_changed ? "no_upload_changed" : "no_upload";
    return clearCookieRedirect(youtubeSetupUrl(APP_URL, clientId, setup, returnTo, campaignId));
  }
  if (connected.ask_made_for_kids) {
    const setup = connected.channel_changed ? "changed" : "1";
    return clearCookieRedirect(youtubeSetupUrl(APP_URL, clientId, setup, returnTo, campaignId));
  }
  return clearCookieRedirect(successUrl);
}
