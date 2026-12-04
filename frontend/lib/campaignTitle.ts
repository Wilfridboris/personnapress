import type { Campaign } from "@/lib/types";

/**
 * One source for a Campaign's name (Kit section 1). The Campaign page H1, its
 * tab title, the Content list, the Calendar and the approval panel all read it
 * here, so a Campaign is never titled in one place and "Untitled" in another.
 */
export type CampaignTitleSource = Pick<
  Campaign,
  "blog_html" | "x_post" | "linkedin_post" | "facebook_post" | "instagram_caption" | "threads_post"
> & {
  origin?: Campaign["origin"];
  generation_job_status?: string | null;
};

export const UNTITLED_CAMPAIGN = "Untitled Campaign";
export const WRITING_TITLE = "Writing";

/** Default cap for a title taken from post text, so a whole post never becomes a heading. */
export const POST_TEXT_TITLE_MAX = 60;

// Post text fields in the order they name a Campaign.
const POST_FIELDS = [
  "x_post",
  "linkedin_post",
  "facebook_post",
  "instagram_caption",
  "threads_post",
] as const;

const NAMED_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
};

/** Decodes named (`&amp;`), decimal (`&#39;`) and hex (`&#x27;`) HTML entities. */
export function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z]+);/gi, (match, code: string) => {
    if (code.startsWith("#")) {
      const hex = code[1] === "x" || code[1] === "X";
      const value = parseInt(code.slice(hex ? 2 : 1), hex ? 16 : 10);
      return Number.isInteger(value) && value > 0 && value <= 0x10ffff ? String.fromCodePoint(value) : match;
    }
    return NAMED_ENTITIES[code.toLowerCase()] ?? match;
  });
}

function clean(text: string): string {
  return decodeEntities(text.replace(/<[^>]+>/g, "")).replace(/\s+/g, " ").trim();
}

function cap(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max).trimEnd()}…` : text;
}

/** The text of the article's first H1 anywhere in the HTML, or null. */
export function articleTitle(html: string | null | undefined): string | null {
  if (!html) return null;
  const match = html.match(/<h1[^>]*>([\s\S]*?)<\/h1>/i);
  return (match && clean(match[1])) || null;
}

/**
 * The article H1, else the clip title, else the first post text (capped at
 * `postTextMax` characters). Null when the Campaign has none of them.
 */
export function campaignTitle(
  campaign: CampaignTitleSource,
  { postTextMax = POST_TEXT_TITLE_MAX }: { postTextMax?: number } = {},
): string | null {
  const fromArticle = articleTitle(campaign.blog_html);
  if (fromArticle) return fromArticle;
  const fromOrigin = campaign.origin?.title ? clean(campaign.origin.title) : "";
  if (fromOrigin) return fromOrigin;
  for (const field of POST_FIELDS) {
    const text = campaign[field];
    const cleaned = text ? text.replace(/\s+/g, " ").trim() : "";
    if (cleaned) return cap(cleaned, postTextMax);
  }
  return null;
}

/** For lists and labels: the Campaign title, never empty. */
export function campaignListTitle(
  campaign: CampaignTitleSource,
  options?: { postTextMax?: number },
): string {
  return campaignTitle(campaign, options) ?? UNTITLED_CAMPAIGN;
}

/** True while the Campaign's text is being written. */
export function isCampaignWriting(campaign: CampaignTitleSource): boolean {
  const status = campaign.generation_job_status;
  return status === "pending" || status === "in_progress";
}

/** For the Campaign page H1 and tab title: the title, "Writing" while writing, else "Untitled Campaign". */
export function campaignPageTitle(campaign: CampaignTitleSource): string {
  return campaignTitle(campaign) ?? (isCampaignWriting(campaign) ? WRITING_TITLE : UNTITLED_CAMPAIGN);
}
