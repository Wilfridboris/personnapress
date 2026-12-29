import { type NextRequest, NextResponse } from "next/server";
import { connectionNotFinishedUrl } from "@/lib/oauthError";
import { parseOAuthStateCookie } from "@/lib/oauthState";
import {
  GITHUB_CODE_COOKIE,
  GITHUB_CONNECTED_VALUE,
  GITHUB_FINISH_PARAM,
  GITHUB_PROOF_REQUIRED,
  GITHUB_REQUESTED_VALUE,
  GITHUB_STATE_COOKIE,
  GITHUB_UPDATED_VALUE,
  githubCookieOptions,
  githubFlow,
  parseInstallationId,
  type GitHubCodeCookie,
  type GitHubNoticeKey,
  type GitHubStateCookie,
} from "@/lib/githubSignIn";
import { startGitHub } from "@/lib/githubStart";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";
const APP_URL = process.env.APP_URL ?? "http://localhost:3000";

const COOKIE_PATH = "/api/auth/github";

/** Refusals of the API that the person can do something about. */
const EXPLAINED: Partial<Record<string, GitHubNoticeKey>> = {
  GITHUB_INSTALLATION_NOT_ACCEPTED: "not_accepted",
  GITHUB_INSTALLATION_GONE: "gone",
};

/** Every connect of this browser that is waiting on GitHub's install page. */
function waitingInstalls(request: NextRequest): { name: string; cookie: GitHubStateCookie }[] {
  return request.cookies.getAll().flatMap(({ name, value }) => {
    if (!name.startsWith(GITHUB_STATE_COOKIE)) return [];
    const cookie = parseOAuthStateCookie(value) as GitHubStateCookie | null;
    return cookie && !cookie.codeVerifier ? [{ name, cookie }] : [];
  });
}

/**
 * Two returns from GitHub land here, because the GitHub App has this one address
 * as its Callback URL and as its Setup URL: from the sign-in (`code`) and from
 * the install page (`installation_id`, `setup_action`).
 */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const state = searchParams.get("state");
  const setupAction = searchParams.get("setup_action");
  const installationId = parseInstallationId(searchParams.get("installation_id"));

  /** Go there and end the named connects. Another tab's stay. */
  const leave = (to: string | NextResponse, ...names: string[]): NextResponse => {
    const response = typeof to === "string" ? NextResponse.redirect(to) : to;
    for (const name of names) response.cookies.set(name, "", { path: COOKIE_PATH, maxAge: 0 });
    return response;
  };
  /** The page, with the GitHub card in view and saying how it went. */
  const connections = (clientId: string, marker: string) =>
    `${APP_URL}/clients/${clientId}/connections?${GITHUB_FINISH_PARAM}=${marker}`;

  // After a change to an installation GitHub sends no state. The change belongs
  // to the connect that is waiting, if that is certain.
  if (state === null && (setupAction === "update" || setupAction === "request")) {
    const waiting = waitingInstalls(request);
    const clients = new Set(waiting.map((w) => w.cookie.clientId));
    const names = waiting.map((w) => w.name);
    if (clients.size !== 1) return leave(connectionNotFinishedUrl(APP_URL));
    const [clientId] = clients;
    if (setupAction === "request") return leave(connections(clientId, GITHUB_REQUESTED_VALUE), ...names);
    // With the sign-in on, signing in again proves everything. It cannot loop:
    // that sign-in no longer waits on the install page. Without it nothing says
    // whose installation this is, so nothing is stored.
    return waiting.some((w) => w.cookie.signIn)
      ? leave(await startGitHub(request, clientId, { afterInstall: true, installationId }), ...names)
      : leave(connections(clientId, GITHUB_UPDATED_VALUE), ...names);
  }

  // Without a usable state cookie there is no proof of which client this was
  // for: go to the fixed notice on /clients.
  const flow = githubFlow(state);
  const stateCookie = `${GITHUB_STATE_COOKIE}${flow}`;
  const cookie = flow
    ? (parseOAuthStateCookie(request.cookies.get(stateCookie)?.value) as GitHubStateCookie | null)
    : null;
  if (!flow || !cookie || cookie.state !== state) {
    return leave(connectionNotFinishedUrl(APP_URL), ...(flow ? [stateCookie] : []));
  }

  const done = (marker: string) => leave(connections(cookie.clientId, marker), stateCookie);
  const withNotice = (notice: GitHubNoticeKey) => done(notice);

  // ── From GitHub's sign-in ──────────────────────────────────────────────────
  if (cookie.codeVerifier) {
    const code = searchParams.get("code");
    const error = searchParams.get("error");
    if (error && error !== "access_denied") {
      // A wrong address or a suspended app, for example. The person cannot fix it.
      console.warn("GitHub refused a sign-in:", /^[a-z_]{1,60}$/.test(error) ? error : "unknown error");
      return withNotice("unavailable");
    }
    if (!code) return withNotice("cancelled");
    const response = done(flow);
    const handover: GitHubCodeCookie = { ...cookie, code, codeVerifier: cookie.codeVerifier };
    response.cookies.set(`${GITHUB_CODE_COOKIE}${flow}`, JSON.stringify(handover), {
      ...githubCookieOptions,
      path: COOKIE_PATH,
    });
    return response;
  }

  // ── From GitHub's install page ─────────────────────────────────────────────

  // An organization install that waits for an owner's approval comes back
  // with no installation id: it is requested, not failed.
  if (setupAction === "request" && !installationId) return done(GITHUB_REQUESTED_VALUE);
  if (!installationId) return withNotice("failed");

  const signInAfterInstall = async () =>
    leave(await startGitHub(request, cookie.clientId, { afterInstall: true, installationId }), stateCookie);
  if (cookie.signIn) return signInAfterInstall();

  try {
    const session = request.cookies.get("session")?.value;
    const res = await fetch(`${BACKEND_URL}/api/v1/clients/${cookie.clientId}/connections/github`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { Cookie: `session=${session}` } : {}) },
      // They picked this account on GitHub, so it may take the place of another one.
      body: JSON.stringify({ installation_id: installationId, replace: true }),
    });
    const body = (await res.json().catch(() => ({}))) as {
      account_identifier?: string | null;
      detail?: { error?: { code?: string } };
    };
    if (res.ok) return done(`${GITHUB_CONNECTED_VALUE}&success=${body.account_identifier ? "github-kept" : "github"}`);
    const code = body?.detail?.error?.code;
    // The sign-in was switched on while this person was at GitHub.
    if (code === GITHUB_PROOF_REQUIRED) return signInAfterInstall();
    return withNotice((code && EXPLAINED[code]) || "failed");
  } catch {
    return withNotice("failed");
  }
}
