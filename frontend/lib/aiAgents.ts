/**
 * Shared words and rules for AI agents (Epic 35). The AI agents page and the
 * consent screen both read their copy from here, so the wording about what an
 * agent can do never drifts between them.
 */
import { APIError } from "@/lib/api";
import { BRAND_NAME } from "@/lib/brand";
import { AI_APPS, appSteps, notYetLine } from "@/lib/aiApps";
import { isPaymentDueStatus, isPlanBlockedStatus } from "@/lib/plans/blocked";
import { EXPIRES_SOON_MS, accessDisplayStatus } from "@/lib/status";
import type { AgentToken, AgentTokenScope, ConnectedApp, RedirectPlace } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

// The server enforces both. Keep them equal to MAX_ACTIVE_TOKENS in
// backend/app/db/repositories/agent_tokens.py and to the name length of
// AgentTokenCreate in backend/app/schemas/agent_token.py.
export const MAX_ACTIVE_TOKENS = 20;
export const TOKEN_NAME_MAX_LENGTH = 80;

// How apps connect, read from lib/aiApps.ts. Copy that depends on it follows the data.
/** True once an app can connect by signing in. */
export const SIGN_IN_READY = AI_APPS.some((app) => app.method === "sign_in" && appSteps(app));
/** Names the apps that cannot connect yet, or null when there are none. */
export const SIGN_IN_PENDING_LINE = notYetLine(AI_APPS);
/** What "Another app" has to support. */
export const ANY_APP_NEEDS = `Any app that supports remote MCP servers and lets you ${SIGN_IN_READY ? "sign in or add an access token" : "add an access token"}.`;
// The rules for apps that sign in. The server enforces both: keep them equal to
// backend/app/db/repositories/oauth.py. Shown only once an app signs in.
export const MAX_CONNECTED_APPS = 20;
export const CONNECTION_UNUSED_DAYS = 90;

// What each level allows.
export const DRAFT_LABEL = "Draft only";
export const FULL_LABEL = "Full access";
export const DRAFT_HINT = "Writes and edits work that waits for your review. It cannot publish.";
export const FULL_HINT = "Can also publish to your real accounts without you checking first.";
export const FULL_WARNING_TITLE = "This agent can publish without you checking first";
export const FULL_WARNING =
  "It can publish and schedule posts on your real accounts, write to your GitHub repository, and change or cancel what is approved or scheduled. It can put articles live on your site, now or at a set time, and change live articles and hide them. Choose Full access only for an agent you trust to do that on its own.";
/** What no agent can do, in groups. The access sheet and NEVER_LINE both come from it. */
const NEVER = [
  ["change your password or billing"],
  ["connect or disconnect a platform"],
  ["create access tokens"],
  ["download your account export", "delete a Client or your account"],
];
const NEVER_ITEMS = NEVER.map((group) => group.join(", or ")).map((s) => s.charAt(0).toUpperCase() + s.slice(1));
/** The same list as one sentence, for the consent screen (35-5). */
export const NEVER_LINE = `No agent can ${NEVER.flat().join(", ").replace(/, (?=[^,]*$)/, ", or ")}.`;
export const ALL_CLIENTS_LINE = "Access covers every Client in your account.";
/** Goes next to the list of what no agent can do: reading is not on it. */
export const APP_READS_LINE = "The AI app can read what is in your account, and its maker's terms apply to what it reads.";
export const PLAN_USE_LINE = "What an agent makes counts toward your plan, the same as when you make it.";
export const ACCESS_QUESTION = "What can this agent do?";
export const ACCESS_INSTRUCTIONS = "Use the arrow keys to move, then press Enter or Space to choose.";

export function accessLevelLabel(scope: AgentTokenScope): string {
  return scope === "full" ? FULL_LABEL : DRAFT_LABEL;
}

/** The access sheet, top to bottom. `level` marks the group of a level: an agent with that level stops after it. */
export const ACCESS_SHEET: ReadonlyArray<{ title: string; level?: AgentTokenScope; items: readonly string[] }> = [
  {
    title: DRAFT_LABEL,
    level: "draft",
    items: [
      "See your Clients, content, articles and results",
      "Add a Client and update a brand voice",
      "Write Campaigns, week plans and hidden articles, and add images and video",
      "Transcribe your recordings, and find and edit clips",
      "Edit a Campaign that needs review and is not scheduled",
    ],
  },
  {
    title: "Full access also",
    level: "full",
    items: [
      "Approve, schedule and publish to your real accounts without you checking first",
      "Change or cancel what is approved or scheduled",
      "Publish a blog to your GitHub repository",
      "Publish, schedule, change and hide articles on your site",
    ],
  },
  {
    title: "No agent can",
    items: NEVER_ITEMS,
  },
];
export const ACCESS_SHEET_NOTE = `${APP_READS_LINE} ${ALL_CLIENTS_LINE} ${PLAN_USE_LINE}`;

// Page and Account section.
const READY_APP_NAMES = AI_APPS.filter((app) => app.id !== "other" && appSteps(app)).map((app) => app.label);
export const SECTION_INTRO = `Let ${READY_APP_NAMES.join(", ")} or another AI app work in ${BRAND_NAME} for you. You decide whether it can publish.`;
export const PAGE_SUBTITLE = `Let an AI app work in ${BRAND_NAME} for you.`;
export const NO_ACCESS_LINE = "No AI app has access yet.";
export const ACCESS_CHECK_FAILED = "We could not check which AI apps have access.";
export const ACCESS_STALE = "We could not check for changes, so this may be out of date.";

// Tokens.
export const TOKENS_INTRO =
  "An access token is a password for one AI app. Use a different token for each app. Changing your password keeps your AI apps connected. Resetting it ends their access.";
export const TOKEN_SAFETY_LINE = "Use the token only to connect your AI app. Do not paste it into a chat.";
/** Under the steps of an app that signs in. */
export const NO_TOKEN_LINE = "You do not need an access token for this app.";
export const TOKENS_LOAD_FAILED = "We could not load your access tokens.";
export const TOKENS_STALE = "We could not check for changes, so this list may be out of date.";
/** An app that signs in needs no token. */
export const TOKENS_EMPTY_LINE = SIGN_IN_READY
  ? "Only an app that does not sign in needs one."
  : "Your AI app needs one to connect.";
export const TOKEN_LIMIT_REASON = `You have ${MAX_ACTIVE_TOKENS} active tokens, the most allowed. Revoke one first.`;
export const TOKEN_EXPIRED_LINE = `This app can no longer reach ${BRAND_NAME}.`;
export const TOKEN_NAME_REQUIRED = "Enter a name for this token.";
export const REPLACES_FULL_LINE = `The old token had ${FULL_LABEL}. This one starts as ${DRAFT_LABEL}.`;

/** Closing the token dialog without a copy: the token is lost, and still counts. */
export const UNCOPIED_CONSEQUENCES = [
  "You will not be able to see this token again.",
  `It stays active and counts toward your ${MAX_ACTIVE_TOKENS} tokens until you revoke it.`,
];

// Connected apps: the ones that signed in.
export const CONNECTED_INTRO = `AI apps you allowed by signing in to ${BRAND_NAME}. Resetting your password disconnects every app.`;
export const CONNECTED_LOAD_FAILED = "We could not load your connected apps.";
export const CONNECTED_EMPTY = { title: "No connected apps.", body: "Choose your AI app above to connect one." };
export const CONNECTED_LEVEL_LINE = "To change what an app can do, disconnect it and connect it again.";
export const CONNECT_AGAIN_LINE = "Connect again from the app.";

/** An app's name for a sentence or a button. It is what the app calls itself. */
export function connectedAppName(app: ConnectedApp): string {
  return app.name || "Unnamed app";
}

/** Where an app sends the browser back to. The name is a claim, so this is always shown with it. */
export function sendsBackText(place: RedirectPlace): string {
  if (place.kind === "computer") return "Sends you back to an app on this computer";
  if (place.kind === "app") return `Sends you back to an app on this device (${place.host})`;
  return `Sends you back to ${place.host}`;
}

export type DisconnectFailure = "sign_in" | "other_account" | "unconfirmed" | "refused";

export function disconnectFailure(err: unknown): DisconnectFailure {
  if (!wasAnswered(err)) return "unconfirmed";
  if (err.status === 401) return "sign_in";
  // The server also answers for an app that is disconnected already, so this one is somebody else's.
  return err.code === "APP_NOT_FOUND" ? "other_account" : "refused";
}

export function disconnectMessage(failure: DisconnectFailure, name: string): string {
  switch (failure) {
    case "sign_in":
      return "Sign in again to disconnect this app.";
    case "other_account":
      return "This app is not in the account that is signed in now. Sign in to the account that has it, then disconnect it.";
    case "unconfirmed":
      return `We could not confirm that ${name} was disconnected. Try again.`;
    default:
      return `${name} was not disconnected. It still has access. Try again.`;
  }
}

// Revoking a token: why it did not work, as far as the browser can know.
export type RevokeFailure = "sign_in" | "other_account" | "unconfirmed" | "refused";

export const REVOKE_MESSAGES: Record<RevokeFailure, string> = {
  sign_in: "Sign in again to revoke this token.",
  other_account:
    "This token is not in the account that is signed in now. Sign in to the account that has it, then revoke it.",
  unconfirmed: "We could not confirm that the token was revoked. Check the list, then try again.",
  refused: "The token was not revoked. It still works. Try again.",
};

/** False when no answer arrived or the server failed on the way: what was asked for may be done. */
function wasAnswered(err: unknown): err is APIError {
  return err instanceof APIError && err.code !== "NETWORK_ERROR" && err.status < 500;
}

/** What a failed revoke means; "check" when only a fresh list can tell. */
export function revokeFailure(err: unknown): "check" | "sign_in" | "refused" {
  if (!wasAnswered(err) || err.code === "TOKEN_NOT_FOUND") return "check";
  return err.status === 401 ? "sign_in" : "refused";
}

export const LOSES_ACCESS = "loses access right away.";
export const WORK_STAYS_LINE = `Everything it made stays in ${BRAND_NAME}.`;
export const SCHEDULED_POSTS_LINE =
  "Posts and articles already scheduled will still go out. To stop one, open its Campaign, or the article in Blog, and select Unschedule.";

/** What revoking a token does, one line each. Only Full access can have posts on the way out. */
export function revokeConsequences(scope: AgentTokenScope): string[] {
  const lines = [`The AI app using this token ${LOSES_ACCESS}`, WORK_STAYS_LINE];
  if (scope === "full") lines.push(SCHEDULED_POSTS_LINE);
  return lines;
}

/** What disconnecting an app does. The person can connect it again, so nothing here is final. */
export function disconnectConsequences(scope: AgentTokenScope): string[] {
  const lines = [`It ${LOSES_ACCESS}`, WORK_STAYS_LINE, "Your connected platforms do not change."];
  if (scope === "full") lines.push(SCHEDULED_POSTS_LINE);
  return lines;
}

/** What a blocked plan means for agents, or null when the plan is not blocked. */
export function agentsPlanBlockedLine(status: string | null | undefined): string | null {
  if (!isPlanBlockedStatus(status)) return null;
  return isPaymentDueStatus(status)
    ? "Agents can read your content, but they cannot create or publish until your payment goes through."
    : "Agents can read your content, but they cannot create or publish until you choose a plan.";
}

// Dates.
const DAY_MS = 24 * 60 * 60 * 1000;
const AGENT_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** "24 Mar 2027" in local time. */
export function formatAgentDate(date: Date): string {
  return AGENT_DATE.format(date);
}

/** "Last used today", "Last used yesterday", "Last used 12 Dec 2026" or "Not used yet". */
export function lastUsedText(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "Not used yet";
  const used = asUtcDate(iso);
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (used >= today) return "Last used today";
  if (used >= yesterday) return "Last used yesterday";
  return `Last used ${formatAgentDate(used)}`;
}

/** The lifetimes a token can have; null is no expiry. */
export type TokenLifetime = 30 | 90 | 365 | null;
export const DEFAULT_TOKEN_LIFETIME: TokenLifetime = 90;

/** The line under the lifetime choice. */
export function lifetimeLine(days: TokenLifetime, now: Date = new Date()): string {
  if (days === null) return "Works until you revoke it.";
  return `Expires on ${formatAgentDate(new Date(now.getTime() + days * DAY_MS))}.`;
}

/** How long an expired token stays in the main list, where people look when an agent stops. */
const RECENTLY_EXPIRED_MS = 30 * DAY_MS;

export interface AgentTokenGroups {
  /** Active tokens, and tokens that expired in the last 30 days. */
  current: AgentToken[];
  /** Revoked tokens, and tokens that expired longer ago. */
  past: AgentToken[];
  active: AgentToken[];
}

export function groupAgentTokens(tokens: AgentToken[], now: Date = new Date()): AgentTokenGroups {
  const groups: AgentTokenGroups = { current: [], past: [], active: [] };
  for (const token of tokens) {
    const status = accessDisplayStatus(token, now)?.key;
    if (status === "revoked") {
      groups.past.push(token);
    } else if (status === "expired") {
      const age = now.getTime() - asUtcDate(token.expires_at!).getTime();
      (age <= RECENTLY_EXPIRED_MS ? groups.current : groups.past).push(token);
    } else {
      groups.current.push(token);
      groups.active.push(token);
    }
  }
  return groups;
}

/** When the next token starts to expire soon or expires, or null when none will. */
export function nextAccessChange(tokens: AgentToken[], now: Date): Date | null {
  const times = tokens.flatMap((token) => {
    if (token.revoked_at || !token.expires_at) return [];
    const end = asUtcDate(token.expires_at).getTime();
    return [end - EXPIRES_SOON_MS, end].filter((time) => time > now.getTime());
  });
  return times.length > 0 ? new Date(Math.min(...times)) : null;
}

/** The status line of the Account section: who has access, who can publish, what ends soon. */
export function accessSummary(tokens: AgentToken[], apps: ConnectedApp[], now: Date = new Date()): string {
  const { active } = groupAgentTokens(tokens, now);
  const connected = apps.filter((app) => !app.expired);
  const total = active.length + connected.length;
  if (total === 0) return NO_ACCESS_LINE;
  const count = (n: number, word: string) => (n > 0 ? [`${n} ${word}${n === 1 ? "" : "s"}`] : []);
  const who = [...count(connected.length, "app"), ...count(active.length, "token")].join(" and ");
  const lines = [`${who} ${total === 1 ? "has" : "have"} access.`];
  const full = [...active, ...connected].filter((access) => access.scope === "full").length;
  if (full > 0) lines.push(`${full} can publish without your review.`);
  const ending = active.filter((t) => accessDisplayStatus(t, now)?.key === "expires_soon");
  if (ending.length === 1) {
    lines.push(`${ending[0].name} expires on ${formatAgentDate(asUtcDate(ending[0].expires_at!))}.`);
  } else if (ending.length > 1) {
    lines.push(`${ending.length} tokens expire soon.`);
  }
  return lines.join(" ");
}

// Creating a token: what each refusal means for the person.
export type CreateTokenFailure = "verify_email" | "sign_in" | "limit" | "rate_limited" | "no_response" | "other";

export const CREATE_TOKEN_MESSAGES: Record<CreateTokenFailure, string> = {
  verify_email: "Verify your email before you create a token.",
  sign_in: "Sign in again to create a token.",
  limit: `You already have ${MAX_ACTIVE_TOKENS} active tokens. Revoke one, then create a new one.`,
  rate_limited: "Too many attempts. Wait a minute and try again.",
  no_response:
    "We could not confirm that the token was created. Check the list and revoke any token you did not copy.",
  other: "The token was not created. Try again.",
};
export const VERIFY_EMAIL_SENT = "Sent. It can take a minute to arrive.";
export const VERIFY_EMAIL_FAILED = "The email was not sent. Try again.";
/** Signing in leaves the page, and the form is not kept. */
export const SIGN_IN_LOSES_FORM = "You will need to fill in this form again.";

export function createTokenFailure(err: unknown): CreateTokenFailure {
  if (!wasAnswered(err)) return "no_response";
  if (err.code === "EMAIL_NOT_VERIFIED") return "verify_email";
  // A sign-in older than the last password reset, or one that has ended.
  if (err.code === "SIGN_IN_AGAIN" || err.status === 401) return "sign_in";
  if (err.code === "TOKEN_LIMIT_REACHED") return "limit";
  if (err.status === 429) return "rate_limited";
  return "other";
}
