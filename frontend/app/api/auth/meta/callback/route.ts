import { type NextRequest, NextResponse } from "next/server";
import { plainProviderError } from "@/lib/oauthError";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function clearCookieRedirect(url: string): NextResponse {
  const res = NextResponse.redirect(url);
  res.cookies.delete("oauth_state_meta");
  return res;
}

type MetaOAuthState = { state: string; clientId: string };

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

  const cookieRaw = request.cookies.get("oauth_state_meta")?.value;
  let oauthState: MetaOAuthState | null = null;
  if (cookieRaw) {
    try {
      oauthState = JSON.parse(cookieRaw) as MetaOAuthState;
    } catch {
      // malformed cookie -- treat as missing
    }
  }

  const connectionsUrl = oauthState?.clientId
    ? `${APP_URL}/clients/${oauthState.clientId}/connections`
    : `${APP_URL}/clients`;

  // Handle provider error and CSRF check before trusting the cookie's returnTo field
  if (error) {
    return clearCookieRedirect(
      `${connectionsUrl}?error=${encodeURIComponent(`Meta authorization failed: ${plainProviderError(errorDescription ?? error)}. Please try connecting again.`)}`
    );
  }

  if (!oauthState || state !== oauthState.state) {
    return clearCookieRedirect(
      `${connectionsUrl}?error=${encodeURIComponent("Authorization failed: the request was tampered with. Please try connecting again.")}`
    );
  }

  // State validated -- cookie is trusted
  const successUrl = `${connectionsUrl}?success=meta`;
  const errorBase = connectionsUrl;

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
        TOKEN_EXCHANGE_FAILED: "Meta authorization failed. Please try connecting again.",
        ACCOUNT_DISCOVERY_FAILED: "Could not fetch your Facebook Pages. Ensure your Instagram is linked to a Facebook Page and try again.",
      };
      const safeMessage = SAFE_META_ERRORS[err?.detail?.error?.code ?? ""] ?? "Meta connection failed. Please try again.";
      return clearCookieRedirect(
        `${errorBase}?error=${encodeURIComponent(safeMessage)}`
      );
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
      const res = NextResponse.redirect(`${connectionsUrl}?meta_picker=1`);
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
    return clearCookieRedirect(
      `${errorBase}?error=${encodeURIComponent("Meta connection failed. Please try again.")}`
    );
  }

  return clearCookieRedirect(successUrl);
}
