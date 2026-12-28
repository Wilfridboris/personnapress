import type { APIError } from "./api";

/** The rules for a password somebody chooses, as the server has them (`NewPassword` in schemas/auth.py). */
export const MIN_CHARS = 8;
// bcrypt only reads the first 72 bytes; the server refuses anything longer.
export const MAX_BYTES = 72;
export const TOO_SHORT = "Use at least 8 characters.";
export const TOO_LONG = "Use a shorter password.";
export const MISMATCH = "The passwords do not match.";

/** Length in characters as a person counts them (code points, not UTF-16 units). */
function charCount(value: string): number {
  return [...value].length;
}

function byteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

/** What to change about a new password, or "" when it is fine. */
export function passwordProblem(value: string): string {
  if (charCount(value) < MIN_CHARS) return TOO_SHORT;
  if (byteLength(value) > MAX_BYTES) return TOO_LONG;
  return "";
}

type ValidationIssue = { loc?: unknown[]; type?: string };

/** Map a FastAPI 422 to what the person can act on. `field`: the name of the password in the request. */
export function classify422(err: APIError, field = "password"): "token" | "short" | "long" | null {
  const issues = (err.detail?.errors as ValidationIssue[] | undefined) ?? [];
  const about = (name: string) => issues.find((issue) => Array.isArray(issue.loc) && issue.loc.includes(name));
  if (about("token")) return "token";
  const issue = about(field);
  if (!issue) return null;
  return issue.type === "string_too_short" ? "short" : "long";
}
