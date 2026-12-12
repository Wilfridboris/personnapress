import { APIError } from "@/lib/api";
import { isPlanBlockedError } from "@/lib/plans/blocked";

export const DEFAULT_CLIENT_FALLBACK = "My brand";
const MAX_CLIENT_NAME = 60;

/**
 * The default Client name for "Finish later" on step 1: the email prefix
 * (before the at sign), at most 60 characters, or "My brand".
 */
export function defaultClientName(email: string | null | undefined): string {
  const prefix = (email ?? "").split("@")[0]?.trim() ?? "";
  if (!prefix) return DEFAULT_CLIENT_FALLBACK;
  return prefix.slice(0, MAX_CLIENT_NAME).trim() || DEFAULT_CLIENT_FALLBACK;
}

/** True for a client-limit (400) or blocked-plan (403) refusal, which offers "See plans". */
export function isPlanRefusal(err: unknown): err is APIError {
  if (err instanceof APIError && err.code === "CLIENT_LIMIT_REACHED") return true;
  return isPlanBlockedError(err);
}
