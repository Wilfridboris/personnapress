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
