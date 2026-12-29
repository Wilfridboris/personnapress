import { APIError } from "@/lib/api";

/** True when the answer was lost or the server broke, so the action may or may not have happened. */
export function isUnclearFailure(err: unknown): boolean {
  return !(err instanceof APIError) || err.status >= 500 || err.code === "NETWORK_ERROR";
}

/** What to tell the person when an action failed: the server's own sentence only when it refused on purpose. */
export function failureText(
  err: unknown,
  offline = "This did not work. Check your connection and try again.",
): string {
  if (!(err instanceof APIError)) return offline;
  return isUnclearFailure(err) || err.code === "UNKNOWN_ERROR"
    ? "This did not work. Try again in a minute."
    : err.message;
}
