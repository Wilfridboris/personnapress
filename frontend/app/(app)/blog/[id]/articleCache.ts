import type { QueryClient } from "@tanstack/react-query";
import type { Article } from "@/lib/types";

/** What publishing, hiding and scheduling change. */
export const STATE_FIELDS = [
  "status",
  "scheduled_at",
  "published_at",
  "first_published_at",
  "unscheduled_reason",
  "campaign_status",
  "updated_at",
] as const satisfies readonly (keyof Article)[];

/** The text of an article, which `text_version` stands for. */
const TEXT_FIELDS = [
  "title",
  "html",
  "excerpt",
  "meta_description",
  "tags",
  "category",
  "author",
  "featured_image_alt",
] as const satisfies readonly (keyof Article)[];

/** A value as it reads: no difference between nothing, null and spaces around it. */
const asRead = (value: unknown): string =>
  Array.isArray(value) ? value.join("\n") : typeof value === "string" ? value.trim() : "";

const sameText = (a: Article, b: Article): boolean => TEXT_FIELDS.every((key) => asRead(a[key]) === asRead(b[key]));

/** The changed fields that hold something else by now: neither what they were changed from, nor the change itself. */
export function clashingFields(
  changes: Record<string, unknown>,
  base: Article,
  stored: Article,
): (keyof Article)[] {
  return (Object.keys(changes) as (keyof Article)[]).filter(
    (key) => asRead(stored[key]) !== asRead(base[key]) && asRead(stored[key]) !== asRead(changes[key]),
  );
}

/**
 * The article with the named fields of an answer. The version of its text
 * comes along only when both hold the same text: with another one it would
 * let the next save go over text that is not on screen.
 */
export function withAnswer(article: Article, answer: Article, keys: readonly (keyof Article)[]): Article {
  const next = { ...article, ...pickFields(answer, keys) };
  return answer.text_version != null && sameText(next, answer) ? { ...next, text_version: answer.text_version } : next;
}

export function pickFields(from: Article, keys: readonly (keyof Article)[]): Partial<Article> {
  return Object.fromEntries(keys.filter((key) => key in from).map((key) => [key, from[key]]));
}

/** Stops the reads of an article that are under way: they can hold what it was before a change. */
export function cancelArticleReads(qc: QueryClient, articleId: string): Promise<void> {
  return qc.cancelQueries({ queryKey: ["article", articleId] });
}

/**
 * Puts the named fields of an answer on the cached article. Only those: the
 * rest of the answer can be older or newer than what the editor shows. When
 * its text is another one, the article is read again, and the page follows it.
 */
export function mergeArticle(
  qc: QueryClient,
  articleId: string,
  answer: Article,
  keys: readonly (keyof Article)[],
): void {
  qc.setQueryData<Article>(["article", articleId], (prev) =>
    prev ? withAnswer(prev, answer, keys) : answer,
  );
  const cached = qc.getQueryData<Article>(["article", articleId]);
  if (answer.text_version != null && cached?.text_version !== answer.text_version) {
    void qc.invalidateQueries({ queryKey: ["article", articleId] });
  }
}
