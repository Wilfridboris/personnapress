/**
 * Plain text from a sign-in provider's error, safe to show in a toast.
 *
 * Providers send HTML entities in error descriptions (LinkedIn sends
 * `&quot;`), and the text is shown as plain text, so entities are decoded.
 * Dashes are replaced: user-facing copy never uses an em dash.
 */
const ENTITIES: Record<string, string> = { quot: '"', amp: "&", apos: "'", lt: "<", gt: ">", nbsp: " " };

export function plainProviderError(value: string | null | undefined): string {
  if (!value) return "";
  let text = value.replace(/&(#x?[0-9a-f]+|[a-z]+);/gi, (whole, code: string) => {
    if (code[0] === "#") {
      const n = code[1].toLowerCase() === "x" ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10);
      return Number.isFinite(n) && n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : whole;
    }
    return ENTITIES[code.toLowerCase()] ?? whole;
  });
  text = text.replace(/\s*(\u2014|\u2013|--+)\s*/g, ", ").replace(/\s+/g, " ").trim();
  return text.replace(/[.\s]+$/, "");
}

/**
 * The one error code a connection callback sends when its state cookie is
 * missing, malformed or does not match. The cookie is the only proof of which
 * client the sign-in was for, so the callback cannot go to that client's
 * connections page and sends no provider text either: `/clients` shows a
 * fixed notice for it.
 */
export const CONNECTION_NOT_FINISHED = "connection_not_finished";

export function connectionNotFinishedUrl(appUrl: string): string {
  return `${appUrl}/clients?error=${CONNECTION_NOT_FINISHED}`;
}
