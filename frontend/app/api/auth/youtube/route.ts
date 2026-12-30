import { createHash, randomBytes } from "crypto";
import { type NextRequest, NextResponse } from "next/server";
import { CLIENT_ID_RE, oauthCallbackTargets, oauthReturnCookieFields, type OAuthReturnTo } from "@/lib/oauthState";
import { YOUTUBE_FAILED, YOUTUBE_NOT_AVAILABLE } from "@/lib/youtube";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

/** YouTube is not part of onboarding. */
const RETURNS: ReadonlySet<OAuthReturnTo> = new Set<OAuthReturnTo>(["media", "connections", "campaign"]);

/**
 * Sends the browser to Google. The keys are on the server only, so the API
 * builds the address and answers without one while they are missing.
 */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const clientId = searchParams.get("client_id");
  if (!clientId || !CLIENT_ID_RE.test(clientId)) {
    return NextResponse.json({ error: "Missing client_id" }, { status: 400 });
  }

  // Fixed keys only (a Campaign return also keeps its UUID id); anything else is dropped.
  const returnFields = oauthReturnCookieFields(searchParams.get("return_to"), searchParams.get("campaign_id"), RETURNS);
  const { errorUrl } = oauthCallbackTargets(APP_URL, clientId, returnFields.returnTo, "youtube", returnFields.campaignId);

  const state = randomBytes(32).toString("hex");
  const codeVerifier = randomBytes(32).toString("base64url");
  const codeChallenge = createHash("sha256").update(codeVerifier).digest("base64url");

  let authorizeUrl: string | null;
  try {
    const session = request.cookies.get("session")?.value;
    const res = await fetch(`${BACKEND_URL}/api/v1/clients/${clientId}/connections/youtube/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { Cookie: `session=${session}` } : {}) },
      body: JSON.stringify({ state, code_challenge: codeChallenge }),
    });
    if (!res.ok) throw new Error(`start answered ${res.status}`);
    authorizeUrl = ((await res.json()) as { authorize_url: string | null }).authorize_url;
  } catch {
    return NextResponse.redirect(errorUrl(YOUTUBE_FAILED));
  }
  if (!authorizeUrl) return NextResponse.redirect(errorUrl(YOUTUBE_NOT_AVAILABLE));

  const response = NextResponse.redirect(authorizeUrl);
  response.cookies.set("oauth_state_youtube", JSON.stringify({ state, clientId, codeVerifier, ...returnFields }), {
    httpOnly: true,
    sameSite: "lax",
    maxAge: 600,
    path: "/",
    secure: process.env.NODE_ENV === "production",
  });
  return response;
}
