/**
 * Pure helpers for the Blog list (s28): address parameters, the date line
 * and the "View live" link. The list and its tests share these.
 */

import { articleGate } from "@/lib/articleSchedule";
import { articleDisplayStatus, formatScheduledDetail } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { ArticleListItem } from "@/lib/types";

export const ARTICLES_PER_PAGE = 20;
export const SEARCH_DEBOUNCE_MS = 300;

interface ReadableParams {
  get(name: string): string | null;
  toString(): string;
}

/** The search text and the 1-based page from the address; a bad page reads as 1. */
export function readArticleListParams(params: ReadableParams): { q: string; page: number } {
  const q = (params.get("q") ?? "").trim();
  const raw = Number.parseInt(params.get("page") ?? "1", 10);
  const page = Number.isFinite(raw) && raw >= 1 ? raw : 1;
  return { q, page };
}

/**
 * The list address with `next` applied: an empty search and page 1 are left
 * out, so the plain list stays at its plain address. Other parameters are kept.
 */
export function articleListHref(
  pathname: string,
  params: ReadableParams,
  next: { q?: string; page?: number },
): string {
  const out = new URLSearchParams(params.toString());
  if (next.q !== undefined) {
    const q = next.q.trim();
    if (q) out.set("q", q);
    else out.delete("q");
  }
  if (next.page !== undefined) {
    if (next.page > 1) out.set("page", String(Math.floor(next.page)));
    else out.delete("page");
  }
  const query = out.toString();
  return query ? `${pathname}?${query}` : pathname;
}

const DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/**
 * "Published 1 Jun 2026" for a published article, "Goes out Tue 5 Jan 2027,
 * 9:00 AM" for a scheduled one and "Updated 4 Jun 2026" for a hidden one, in
 * the reader's time zone; null when the date does not parse. A scheduled time
 * that has passed reads "Was due". "Goes out" is said only when the Campaign,
 * if there is one, lets it go out; otherwise the line is "Scheduled for" with
 * a note on what holds it.
 */
export function articleDateLine(
  article: Pick<ArticleListItem, "status" | "published_at" | "updated_at"> &
    Partial<Pick<ArticleListItem, "scheduled_at" | "campaign_id" | "campaign_status">>,
  now: Date = new Date(),
): { label: string; text: string; iso: string; note?: string } | null {
  if (articleDisplayStatus(article).key === "scheduled") {
    const text = formatScheduledDetail(article.scheduled_at);
    if (!text) return null;
    const at = asUtcDate(article.scheduled_at!);
    const gate = articleGate({ campaign_id: article.campaign_id ?? null, campaign_status: article.campaign_status });
    const label = at <= now ? "Was due" : gate === "free" ? "Goes out" : "Scheduled for";
    const note =
      gate === "needs_review"
        ? "Its Campaign needs review"
        : gate === "rejected"
          ? "Its Campaign was rejected"
          : undefined;
    return { label, text, iso: at.toISOString(), note };
  }
  const published = article.status === "published";
  const source = published ? article.published_at : article.updated_at;
  if (!source) return null;
  const date = asUtcDate(source);
  if (Number.isNaN(date.getTime())) return null;
  return { label: published ? "Published" : "Updated", text: DATE.format(date), iso: date.toISOString() };
}

/**
 * The live article's address, only for a published article and only an
 * http or https link (never javascript: or data:). The server sends the
 * recorded permalink whatever the status, so a hidden article gets none.
 */
export function articleLiveUrl(article: Pick<ArticleListItem, "status" | "live_url">): string | undefined {
  if (article.status !== "published") return undefined;
  const url = article.live_url?.trim();
  return url && /^https?:\/\/[^\s]+$/i.test(url) ? url : undefined;
}
