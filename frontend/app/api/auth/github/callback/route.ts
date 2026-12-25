import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl } from "@/lib/oauthError";
import { parseOAuthStateCookie } from "@/lib/oauthState";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const APP_URL = process.env.APP_URL ?? "http://localhost:3000";

function notFinished(): NextResponse {
  const response = NextResponse.redirect(connectionNotFinishedUrl(APP_URL));
  response.cookies.delete("github_oauth_state");
  return response;
}

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const state = searchParams.get("state");
  const installationId = searchParams.get("installation_id");
  const setupAction = searchParams.get("setup_action");

  // Without a usable state cookie there is no proof of which client this
  // install was for: go to the fixed notice on /clients.
  const cookieData = parseOAuthStateCookie(request.cookies.get("github_oauth_state")?.value);
  if (!cookieData) return notFinished();

  // Normal install flow: validate CSRF state param.
  // Update/configure flow (setup_action=update, no state): GitHub calls the
  // setup URL without a state param. We accept this only when the
  // github_oauth_state cookie is present (set moments ago by /api/auth/github),
  // which proves the request originated from a PersonPress-initiated flow.
  if (setupAction !== "update" && cookieData.state !== state) return notFinished();

  const { clientId } = cookieData;
  const connectionsUrl = `${APP_URL}/clients/${clientId}/connections`;

  // An organization install that waits for an owner's approval comes back
  // with no installation id: it is requested, not failed.
  if (setupAction === "request" && !installationId) {
    const response = NextResponse.redirect(`${connectionsUrl}?success=github-requested`);
    response.cookies.delete("github_oauth_state");
    return response;
  }

  if (!installationId || !/^\d+$/.test(installationId)) {
    const response = NextResponse.redirect(`${connectionsUrl}?error=${encodeURIComponent("GitHub connection failed. Try again.")}`);
    response.cookies.delete("github_oauth_state");
    return response;
  }

  try {
    const sessionCookie = request.cookies.get("session")?.value;
    const backendRes = await fetch(
      `${BACKEND_URL}/api/v1/clients/${clientId}/connections/github`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(sessionCookie ? { Cookie: `session=${sessionCookie}` } : {}),
        },
        body: JSON.stringify({ installation_id: installationId }),
      }
    );

    if (!backendRes.ok) {
      const message =
        backendRes.status === 409
          ? "This GitHub account is already connected to another PersonPress account."
          : "GitHub connection failed. Try again.";
      const response = NextResponse.redirect(`${connectionsUrl}?error=${encodeURIComponent(message)}`);
      response.cookies.delete("github_oauth_state");
      return response;
    }
  } catch {
    const response = NextResponse.redirect(`${connectionsUrl}?error=${encodeURIComponent("GitHub connection failed. Try again.")}`);
    response.cookies.delete("github_oauth_state");
    return response;
  }

  const response = NextResponse.redirect(`${connectionsUrl}?success=github`);
  response.cookies.delete("github_oauth_state");
  return response;
}
