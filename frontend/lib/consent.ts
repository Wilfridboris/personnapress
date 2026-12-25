/**
 * The page where someone lets an AI app in (Story 35-5): its words, its rules
 * and its calls. Everything it shows comes from the server, never from the address.
 */
import { MAX_CONNECTED_APPS } from "@/lib/aiAgents";
import { APIError, apiErrorFromBody } from "@/lib/api";
import { BRAND_NAME } from "@/lib/brand";
import type { AgentTokenScope, RedirectPlace } from "@/lib/types";

/** Where an app sends the browser back to, for a sentence or on its own line. */
export function placeLabel(place: RedirectPlace): string {
  if (place.kind === "computer") return "An app on this computer";
  if (place.kind === "app") return `An app on this device (${place.host})`;
  return place.host;
}

export interface ConsentReady {
  state: "ready";
  /** Which request this is about. Every answer about one the server knows has it. */
  request_id: string;
  app_name: string | null;
  redirect: RedirectPlace;
  email: string;
}

export type ConsentRequest =
  | ConsentReady
  | { state: "verify_email"; request_id?: string | null; email: string }
  | {
      request_id?: string | null;
      state:
        | "invalid"
        | "expired"
        | "connected"
        | "signed_out"
        | "sign_in_again"
        | "finish_setup"
        /** The server could not be asked when the link was opened. */
        | "unavailable"
        /** Only here: this browser has since opened another request. */
        | "replaced";
    };

// Copy.
export const consentTitle = (name: string | null) =>
  name ? `Let "${name}" use ${BRAND_NAME}?` : `Let an AI app use ${BRAND_NAME}?`;
export const NOT_CHECKED_TITLE = `${BRAND_NAME} has not checked this app`;
export function notCheckedBody(place: RedirectPlace): string {
  const end =
    place.kind === "web"
      ? `and ${place.host} is the address you expect.`
      : "from an app on this device.";
  return `Its name is what the app calls itself. Continue only if you just started this yourself ${end}`;
}
export const STOP_LINE = "You can stop this at any time in Account, AI agents.";
/** After a click on Allow that came too soon to be meant. */
export const ALLOW_AGAIN = "Choose Allow again.";
/** Once the way back to the app was used: the code in it works only once. */
export const APP_WAITS_LINE = "If the app is still waiting, connect again from the app.";
export const ALLOW_FAILED = "The app was not connected. Try again.";
export const PAGE_CHANGED = "Something changed since you opened this page. Check it again, then choose Allow.";
export const APPS_FULL = `You already have ${MAX_CONNECTED_APPS} connected apps. Disconnect one, then come back here and choose Allow.`;
export const LOAD_FAILED = "We could not load this request.";

export const CONSENT_SCREENS = {
  allowed: { title: "You are connected", body: "Go back to the app to continue. You can close this tab." },
  canceled: { title: "Nothing was connected", body: "You can close this tab." },
  expired: {
    title: "This request has expired",
    body: `Go back to your AI app and connect again. If this keeps happening, allow cookies for ${BRAND_NAME}.`,
  },
  replaced: {
    title: "This page is out of date",
    body: "A newer request was opened in this browser. Continue there, or go back to your AI app and connect again.",
  },
  invalid: {
    title: "This request is not valid",
    body: `${BRAND_NAME} cannot tell which app sent you here. Go back to your AI app and connect again. If you see this again, remove ${BRAND_NAME} from the app and add it again.`,
  },
  unavailable: {
    title: "Something went wrong",
    body: "Wait a minute, then go back to your AI app and connect again.",
  },
  /** Cancel got no answer, and nobody could say what became of the request. */
  unsure: {
    title: "We could not cancel this request",
    body: `${BRAND_NAME} did not answer. No app is connected unless you choose Allow. You can close this tab.`,
  },
  verify: {
    title: "Verify your email first",
    body: (email: string) => `Open the link we sent to ${email}. Then go back to your AI app and connect again.`,
  },
  setup: {
    title: `Finish setting up ${BRAND_NAME} first`,
    body: "An agent needs a Client to work with. When you finish, go back to your AI app and connect again.",
  },
} as const;

// Calls. They go to this site's own server, which holds the request's secret.
const TIMEOUT_MS = 20_000;

async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
    ...(body !== undefined && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
  const data = await response.json().catch(() => undefined);
  if (!response.ok || !data) throw apiErrorFromBody(data, response.status);
  return data as T;
}

export const consentApi = {
  request: () => call<ConsentRequest>("/oauth/request"),
  /** The account's address goes along, so the answer counts only for what the page showed. */
  allow: (asked: ConsentReady, level: AgentTokenScope) =>
    call<{ redirect_to: string }>("/oauth/allow", { request_id: asked.request_id, email: asked.email, level }),
  cancel: (asked: ConsentReady) => call<{ redirect_to: string }>("/oauth/cancel", { request_id: asked.request_id }),
};

export type AllowFailure = "expired" | "invalid" | "sign_in" | "changed" | "full" | "failed";

/** What a refused Allow means for the person. */
export function allowFailure(err: unknown): AllowFailure {
  if (!(err instanceof APIError)) return "failed";
  switch (err.code) {
    case "REQUEST_EXPIRED":
      return "expired";
    case "REQUEST_NOT_VALID":
      return "invalid";
    case "SIGN_IN_AGAIN":
    case "SIGNED_OUT":
      return "sign_in";
    case "PAGE_OUT_OF_DATE":
    case "VERIFY_EMAIL":
    case "FINISH_SETUP":
      return "changed";
    case "APP_LIMIT_REACHED":
      return "full";
    default:
      return err.status === 401 ? "sign_in" : "failed";
  }
}

const CODE_SCHEMES = new Set(["javascript:", "data:", "vbscript:", "blob:", "file:", "about:", "view-source:"]);

/** The server checks an app's address when the app registers. This is the last look before the browser goes there. */
export function safeAddress(address: unknown): string | null {
  if (typeof address !== "string") return null;
  try {
    return CODE_SCHEMES.has(new URL(address).protocol) ? null : address;
  } catch {
    return null;
  }
}

/** Leaves for the app's address, which can be a website, this computer or an app's own link. */
export function goTo(address: string): void {
  window.location.assign(address);
}
