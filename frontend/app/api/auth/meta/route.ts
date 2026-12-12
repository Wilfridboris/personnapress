import { type NextRequest, NextResponse } from "next/server";
import { randomBytes } from "crypto";
import { oauthReturnCookieFields } from "@/lib/oauthState";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const clientId = searchParams.get("client_id");
  if (!clientId) {
    return NextResponse.json({ error: "Missing client_id" }, { status: 400 });
  }

  const metaAppId = process.env.NEXT_PUBLIC_META_APP_ID;
  const metaConfigId = process.env.NEXT_PUBLIC_META_OAUTH_CONFIG_ID;
  if (!metaAppId || !metaConfigId) {
    return NextResponse.json({ error: "Meta OAuth is not configured" }, { status: 500 });
  }

  const state = randomBytes(32).toString("hex");
  // Fixed keys only (a Campaign return also keeps its UUID id); anything else is dropped.
  const returnFields = oauthReturnCookieFields(searchParams.get("return_to"), searchParams.get("campaign_id"));
  const cookieValue = JSON.stringify({ state, clientId, ...returnFields });

  const authUrl = new URL("https://www.facebook.com/v25.0/dialog/oauth");
  authUrl.searchParams.set("client_id", metaAppId);
  authUrl.searchParams.set("redirect_uri", `${APP_URL}/api/auth/meta/callback`);
  authUrl.searchParams.set("response_type", "code");
  authUrl.searchParams.set("state", state);
  authUrl.searchParams.set("config_id", metaConfigId);

  const response = NextResponse.redirect(authUrl.toString());
  response.cookies.set("oauth_state_meta", cookieValue, {
    httpOnly: true,
    sameSite: "lax",
    maxAge: 600,
    path: "/",
    secure: process.env.NODE_ENV === "production",
  });
  return response;
}
