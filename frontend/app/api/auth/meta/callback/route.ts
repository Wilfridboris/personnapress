import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";
import {
  oauthCallbackTargets,
  oauthPagePickerUrl,
  oauthProviderErrorUrl,
  parseOAuthStateCookie,
} from "@/lib/oauthState";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_meta");
  return res;
}

type MetaOAuthState = { state: string; clientId: string; returnTo?: string; campaignId?: string };

type MetaPageOption = {
  id: string;
  name: string;
  has_instagram: boolean;
  instagram_username: string | null;
};

type MetaPageOptions = {
  clientId: string;
  pages: MetaPageOption[];
};

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const state = searchParams.get("state");
  const error = searchParams.get("error");
  const errorDescription = searchParams.get("error_description");

  // A cookie that is missing, malformed or without a valid client counts as missing.
  const oauthState = parseOAuthStateCookie(request.cookies.get("oauth_state_meta")?.value) as MetaOAuthState | null;

  // Without a usable cookie there is no proof of which client this sign-in was
  // for: every outcome goes to the fixed notice on /clients, with no provider text.
  if (!oauthState) return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));

  // Handle provider error and CSRF check before trusting the cookie's returnTo field
  // A provider error that carries a state must match the cookie; one without a
  // state (some providers omit it) keeps the provider text on the client's page.
  if (error && state !== null && state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  if (error) {
    // A cancelled sign-in keeps its way back ("Post my media", a Campaign page or
    // the Connections tab), but only when the provider echoed the state
    // (otherwise the cookie is not proven).
    return clearCookieRedirect(
      oauthProviderErrorUrl(
        APP_URL,
        oauthState,
        state === oauthState.state,
        `Meta authorization failed: ${plainProviderError(errorDescription ?? error)}. Try connecting again.`,
      ),
    );
  }

  if (state !== oauthState.state) {
    return clearCookieRedirect(connectionNotFinishedUrl(APP_URL));
  }

  // State validated: the cookie is trusted; its return key picks the redirect targets
  // ("Post my media" step 2, a Campaign page, the Connections tab or page).
  const { successUrl, errorUrl } = oauthCallbackTargets(
    APP_URL,
    oauthState.clientId,
    oauthState.returnTo,
    "meta",
    oauthState.campaignId,
  );

  try {
    const backendResp = await fetch(
      `${BACKEND_URL}/api/v1/clients/${oauthState.clientId}/connections/meta/callback`,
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
      const err = await backendResp.json().catch(() => ({})) as { detail?: { error?: { code?: string } } };
      const SAFE_META_ERRORS: Record<string, string> = {
        TOKEN_EXCHANGE_FAILED: "Meta authorization failed. Try connecting again.",
        ACCOUNT_DISCOVERY_FAILED: "Could not fetch your Facebook Pages. Ensure your Instagram is linked to a Facebook Page and try again.",
      };
      const safeMessage = SAFE_META_ERRORS[err?.detail?.error?.code ?? ""] ?? "Meta connection failed. Try again.";
      return clearCookieRedirect(errorUrl(safeMessage));
    }

    const respData = await backendResp.json().catch(() => ({})) as {
      status?: string;
      pages?: MetaPageOption[];
      connected_platforms?: string[];
    };

    if (respData.status === "page_selection_required" && respData.pages?.length) {
      const metaPageOptions: MetaPageOptions = {
        clientId: oauthState.clientId,
        pages: respData.pages,
      };
      // The page is chosen in the Connections component, which then carries the return on.
      const res = NextResponse.redirect(
        oauthPagePickerUrl(APP_URL, oauthState.clientId, oauthState.returnTo, oauthState.campaignId),
      );
      res.cookies.delete("oauth_state_meta");
      res.cookies.set("meta_page_options", JSON.stringify(metaPageOptions), {
        httpOnly: false,
        sameSite: "lax",
        maxAge: 600,
        path: "/",
        secure: process.env.NODE_ENV === "production",
      });
      return res;
    }
  } catch {
    return clearCookieRedirect(errorUrl("Meta connection failed. Try again."));
  }

  return clearCookieRedirect(successUrl);
}
