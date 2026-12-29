/** The article as plain text: its blocks with an empty line between them, list items on their own lines. */
export function articlePlainText(title: string, html: string): string {
  const { body } = new DOMParser().parseFromString(html, "text/html");
  const blocks = [...body.children].map((block) =>
    block.matches("ul, ol")
      ? [...block.children].map((item) => `- ${item.textContent?.trim() ?? ""}`).join("\n")
      : (block.textContent?.trim() ?? ""),
  );
  return [title.trim(), ...blocks].filter(Boolean).join("\n\n");
}

/**
 * Copies the title and the text of an article. With its headings and links
 * where the browser can, so it pastes into a new article as it was. False when
 * the browser refuses.
 */
export async function copyArticle(title: string, html: string): Promise<boolean> {
  const plain = articlePlainText(title, html);
  try {
    if (typeof ClipboardItem !== "undefined" && typeof navigator.clipboard?.write === "function") {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/plain": new Blob([plain], { type: "text/plain" }),
          "text/html": new Blob([html], { type: "text/html" }),
        }),
      ]);
      return true;
    }
  } catch {
    // Plain text can still work.
  }
  try {
    await navigator.clipboard.writeText(plain);
    return true;
  } catch {
    return false;
  }
}
