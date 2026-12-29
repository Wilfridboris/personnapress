import { afterEach, describe, expect, it, vi } from "vitest";
import { articlePlainText, copyArticle } from "@/lib/copyArticle";

afterEach(() => vi.unstubAllGlobals());

describe("copying an article", () => {
  it("keeps the blocks and the list items apart", () => {
    expect(articlePlainText(" Title ", "<h2>Why</h2><p>One &amp; <strong>two</strong></p><p></p><ul><li><p>a</p></li><li><p>b</p></li></ul>")).toBe(
      "Title\n\nWhy\n\nOne & two\n\n- a\n- b",
    );
  });

  it("copies plain text where rich text is not possible, and says when nothing is", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("ClipboardItem", undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyArticle("T", "<p>x</p>")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("T\n\nx");
    vi.stubGlobal("navigator", {});
    expect(await copyArticle("T", "<p>x</p>")).toBe(false);
  });
});
