/**
 * Connecting GitHub (story 36-3). `/api/auth/github` starts it, the callback
 * brings the browser back to the Connections page with `?github=<flow>`, and
 * the page then asks `/api/auth/github/finish` for the outcome. The outcome can
 * be a list of accounts too long for a cookie or an address, so it travels as
 * the answer to that request and lives only in the page.
 *
 * Every sign-in has cookies of its own, named after its state, so two tabs
 * never take each other's.
 */
import { apiErrorFromBody } from "@/lib/api";
import { parseOAuthStateCookie, type OAuthStateCookie } from "@/lib/oauthState";

/** Between the start and GitHub's return. The flow follows. */
export const GITHUB_STATE_COOKIE = "github_oauth_state_";
/** Between GitHub's return and the page's request for the outcome. The flow follows. */
export const GITHUB_CODE_COOKIE = "github_oauth_code_";

/** On the Connections page: a flow to finish, one of the values below, or the key of a notice. */
export const GITHUB_FINISH_PARAM = "github";
/** GitHub saved a change to an installation, but nothing says whose it is. */
export const GITHUB_UPDATED_VALUE = "updated";
/** Connected on the way back. A toast says so; this only brings the card into view. */
export const GITHUB_CONNECTED_VALUE = "connected";
/** GitHub asked an owner of the organization to approve the app. */
export const GITHUB_REQUESTED_VALUE = "requested";

export interface GitHubNotice {
  tone: "danger" | "info";
  text: string;
}

export const GITHUB_FAILED = "GitHub connection failed. Try again.";

/**
 * What the way back from GitHub can say on the card. The address carries only
 * the key, so nobody can put words of their own on our page with a link.
 */
export const GITHUB_NOTICES = {
  failed: { tone: "danger", text: GITHUB_FAILED },
  cancelled: {
    tone: "danger",
    text: "The GitHub sign-in was not completed. Try again from the GitHub Pages card.",
  },
  unavailable: {
    tone: "danger",
    text: "GitHub sign-in is not available right now. Try again later. If it keeps happening, write to support@personnapress.com.",
  },
  not_started: { tone: "danger", text: "The account was not connected. Try again from the GitHub Pages card." },
  other_site: {
    tone: "danger",
    text: "GitHub can only be connected from this page. Try again from the GitHub Pages card.",
  },
  not_accepted: {
    tone: "danger",
    text: "We could not confirm that this GitHub account is yours. Try again in a minute. If PersonPress was installed on it more than an hour ago, remove the app on GitHub and install it again. That cuts off every other connection that uses it. If it still does not work, write to support@personnapress.com.",
  },
  gone: {
    tone: "danger",
    text: "PersonPress cannot open this GitHub account any more. The app was removed or suspended there. Try again from the GitHub Pages card.",
  },
} as const satisfies Record<string, GitHubNotice>;

export type GitHubNoticeKey = keyof typeof GITHUB_NOTICES;

export function githubNotice(value: string): GitHubNotice | null {
  return Object.hasOwn(GITHUB_NOTICES, value) ? GITHUB_NOTICES[value as GitHubNoticeKey] : null;
}

// An owner can take days to approve the app, so the card remembers that it was asked.
const approvalKey = (clientId: string) => `github_owner_asked:${clientId}`;

export function isOwnerAsked(clientId: string): boolean {
  try {
    return window.localStorage.getItem(approvalKey(clientId)) !== null;
  } catch {
    return false; // no window, or storage is blocked
  }
}

export function rememberOwnerAsked(clientId: string, asked: boolean): void {
  try {
    if (asked) window.localStorage.setItem(approvalKey(clientId), "1");
    else window.localStorage.removeItem(approvalKey(clientId));
  } catch {
    // Storage is blocked: the notice lasts as long as the page.
  }
}

/** The part of a state that names its cookies, or undefined when it is not one of our states. */
export function githubFlow(state: string | null | undefined): string | undefined {
  return state && /^[0-9a-f]{64}$/.test(state) ? state.slice(0, 16) : undefined;
}

export function isGitHubFlow(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{16}$/.test(value);
}

/** The server asks for GitHub's sign-in before it accepts an account or lists repositories. */
export const GITHUB_PROOF_REQUIRED = "GITHUB_PROOF_REQUIRED";
/** The app was removed from the account or suspended there. */
const GITHUB_INSTALLATION_GONE = "GITHUB_INSTALLATION_GONE";
/** Connecting would drop the repository chosen before, so the person decides. */
const GITHUB_CHOICE_REQUIRED = "GITHUB_CHOICE_REQUIRED";

export type GitHubStateCookie = OAuthStateCookie & {
  /** Set only on the way to GitHub's sign-in, never on the way to its install page. */
  codeVerifier?: string;
  /** GitHub's sign-in is on: an install must be followed by one. */
  signIn?: boolean;
  /** Show the accounts even when there is one. */
  choose?: boolean;
  /** The installation GitHub's address named. It only picks the first choice in the list. */
  installationId?: string;
  /** This sign-in follows an install, so an empty list must not lead to another one. */
  afterInstall?: boolean;
};

export type GitHubCodeCookie = GitHubStateCookie & { code: string; codeVerifier: string };

export function parseGitHubCodeCookie(raw: string | undefined): GitHubCodeCookie | null {
  const data = parseOAuthStateCookie(raw);
  return data && typeof data.code === "string" && typeof data.codeVerifier === "string"
    ? (data as GitHubCodeCookie)
    : null;
}

export const githubCookieOptions = {
  httpOnly: true,
  sameSite: "lax",
  maxAge: 600,
  secure: process.env.NODE_ENV === "production",
} as const;

/** An installation number from an address, or undefined. */
export function parseInstallationId(raw: string | null | undefined): string | undefined {
  return raw && /^\d{1,20}$/.test(raw) ? raw : undefined;
}

export interface GitHubStartOptions {
  /** Let the person pick the account, also when there is only one. */
  choose?: boolean;
  /** Go to GitHub's install page. */
  install?: boolean;
  /** With `choose`: an installation GitHub did not list yet, to be preselected once it does. */
  installationId?: string;
}

export function githubStartHref(clientId: string, { choose, install, installationId }: GitHubStartOptions = {}): string {
  const params = new URLSearchParams({ client_id: clientId });
  if (choose) params.set("choose", "1");
  if (install) params.set("install", "1");
  if (choose && installationId) params.set("installation", installationId);
  return `/api/auth/github?${params}`;
}

export interface GitHubAccountOption {
  installation_id: string;
  login: string;
  type: string;
  /** How many repositories this person can write to. */
  repositories: number;
  /** Only `ok` can be connected. closed: GitHub refused the list; failed: it did not answer. */
  state: "ok" | "read_only" | "suspended" | "closed" | "failed";
  /** The repository chosen before stays chosen with this account. */
  keeps_repository: boolean;
  /** This Client is connected to it now. */
  in_use: boolean;
}

export interface GitHubAccountChoice {
  status: "choose";
  accounts: GitHubAccountOption[];
  /** What GitHub confirmed, sealed by the API. Goes back with the choice. */
  proof: string;
  /** The account the person came from, when it can be used. */
  preselected: string | null;
  /** The installation the person came from, while GitHub does not list it yet. */
  missing: string | null;
  current_repository: string | null;
}

export type GitHubSignInOutcome =
  /** `account_identifier`: the repository that stayed chosen, if any. */
  | { status: "connected"; account_identifier: string | null }
  | { status: "install" }
  /** Installed a moment ago, but GitHub does not list it for this person. */
  | { status: "not_listed" }
  | GitHubAccountChoice;

/** Ask for the outcome of the sign-in GitHub just returned from. Works once per sign-in. */
export async function finishGitHubSignIn(clientId: string, flow: string): Promise<GitHubSignInOutcome> {
  const res = await fetch("/api/auth/github/finish", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ client_id: clientId, flow }),
  });
  const data = (await res.json().catch(() => undefined)) as Record<string, unknown> | undefined;
  if (!res.ok || !data) throw apiErrorFromBody(data, res.status, GITHUB_FAILED);
  return data as GitHubSignInOutcome;
}

function hasCode(error: unknown, code: string): boolean {
  return error instanceof Error && (error as { code?: unknown }).code === code;
}

export function needsGitHubSignIn(error: unknown): boolean {
  return hasCode(error, GITHUB_PROOF_REQUIRED);
}

export function isGitHubInstallationGone(error: unknown): boolean {
  return hasCode(error, GITHUB_INSTALLATION_GONE);
}

/** Where to go on GitHub to get past this refusal, or null when leaving the page would not help. */
export function githubWayOn(clientId: string, error: unknown): string | null {
  if (needsGitHubSignIn(error)) return githubStartHref(clientId);
  if (isGitHubInstallationGone(error) || hasCode(error, GITHUB_CHOICE_REQUIRED)) {
    return githubStartHref(clientId, { choose: true });
  }
  return null;
}

/** Leave the page for a sign-in. Separate so tests can watch it. */
export function leaveFor(url: string): void {
  window.location.assign(url);
}
