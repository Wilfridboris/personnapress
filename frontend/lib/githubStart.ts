import { createHash, randomBytes } from "crypto";
import { type NextRequest, NextResponse } from "next/server";
import {
  GITHUB_FINISH_PARAM,
  GITHUB_STATE_COOKIE,
  githubCookieOptions,
  githubFlow,
  type GitHubNoticeKey,
  type GitHubStartOptions,
  type GitHubStateCookie,
} from "@/lib/githubSignIn";

const APP_URL = process.env.APP_URL ?? "http://localhost:3000";
const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const GITHUB_APP_SLUG = process.env.GITHUB_APP_SLUG ?? "";

export interface GitHubStart extends GitHubStartOptions {
  /** The person comes from the install page. Only the callback knows this, never an address. */
  afterInstall?: boolean;
}

export function githubNoticeRedirect(clientId: string, notice: GitHubNoticeKey): NextResponse {
  return NextResponse.redirect(`${APP_URL}/clients/${clientId}/connections?${GITHUB_FINISH_PARAM}=${notice}`);
}

/**
 * Sends the browser to GitHub. Used by the start route and by the callback:
 * after an install the callback starts the sign-in itself, because a redirect
 * that began at github.com looks cross-site to the start route.
 *
 * With GitHub's sign-in on, the API gives the address to sign in at; otherwise
 * (or with `install`) this goes to the install page.
 */
export async function startGitHub(
  request: NextRequest,
  clientId: string,
  { choose, install, afterInstall, installationId }: GitHubStart = {},
): Promise<NextResponse> {
  if (!GITHUB_APP_SLUG) {
    return NextResponse.json({ error: "GitHub App is not configured" }, { status: 500 });
  }

  const state = randomBytes(32).toString("hex");
  const codeVerifier = randomBytes(32).toString("base64url");
  const codeChallenge = createHash("sha256").update(codeVerifier).digest("base64url");

  let authorizeUrl: string | null;
  try {
    const session = request.cookies.get("session")?.value;
    const res = await fetch(`${BACKEND_URL}/api/v1/clients/${clientId}/connections/github/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { Cookie: `session=${session}` } : {}) },
      body: JSON.stringify({ state, code_challenge: codeChallenge, choose: choose === true }),
    });
    if (!res.ok) throw new Error(`start answered ${res.status}`);
    authorizeUrl = ((await res.json()) as { authorize_url: string | null }).authorize_url;
  } catch {
    return githubNoticeRedirect(clientId, "failed");
  }

  // The sign-in was switched off while this person was on the install page. They
  // just came from there, so do not send them back.
  if (!authorizeUrl && afterInstall) return githubNoticeRedirect(clientId, "not_started");

  const cookie: GitHubStateCookie = { state, clientId };
  let target = `https://github.com/apps/${GITHUB_APP_SLUG}/installations/new?state=${state}`;
  if (authorizeUrl) {
    cookie.signIn = true;
    if (!install) {
      target = authorizeUrl;
      cookie.codeVerifier = codeVerifier;
      if (choose) cookie.choose = true;
      if (afterInstall) cookie.afterInstall = true;
      if (installationId) cookie.installationId = installationId;
    }
  }

  const response = NextResponse.redirect(target);
  response.cookies.set(`${GITHUB_STATE_COOKIE}${githubFlow(state)}`, JSON.stringify(cookie), {
    ...githubCookieOptions,
    path: "/api/auth/github",
  });
  return response;
}
