/**
 * What a YouTube Short's card says about its choices and its result (Story
 * 32-6). The server's checks stay the only rules: nothing here decides
 * whether a post can go out.
 */
import { SHORT_DESCRIPTION_MAX_BYTES, SHORT_TITLE_MAX, countChars, utf8Bytes } from "@/lib/platformLimits";
import type { CampaignPostFormatState, ShortContent, ShortVisibility } from "@/lib/types";

export const YOUTUBE_STUDIO_URL = "https://studio.youtube.com";

export const VISIBILITY_LABELS: Record<ShortVisibility, string> = {
  public: "Public",
  unlisted: "Unlisted",
  private: "Private",
};

export const VISIBILITY_LINES: Record<ShortVisibility, string> = {
  public: "Anyone on YouTube can find and watch it.",
  unlisted: "Only people with the link can watch it.",
  private: "Only you and people you invite on YouTube can watch it.",
};

export const ADD_TITLE = "Add a title.";
export const DESCRIPTION_TOO_LONG = "The description is too long for YouTube. Shorten it to save.";
export const STILL_PROCESSING = "YouTube is still processing it, so it may take a while to appear.";

/** The saved content of a Short, with the values a new one starts with. */
export function shortContent(state: CampaignPostFormatState): ShortContent {
  const content = (state.content ?? {}) as Partial<ShortContent>;
  return {
    title: content.title ?? "",
    caption: content.caption ?? "",
    visibility: content.visibility ?? "public",
    made_for_kids: content.made_for_kids ?? null,
    altered_content: content.altered_content ?? false,
  };
}

const HAS_SIGNS = /[<>]/;

/** Why YouTube would refuse this title. An empty one can be saved: the ready line asks for it. */
export function titleError(title: string): string | null {
  const over = countChars("youtube", title) - SHORT_TITLE_MAX;
  if (over > 0) return `${over} character${over === 1 ? "" : "s"} over the limit. Shorten it to save.`;
  return HAS_SIGNS.test(title) ? "YouTube does not allow < or > in a title. Remove them to save." : null;
}

export function descriptionError(description: string): string | null {
  if (utf8Bytes(description) > SHORT_DESCRIPTION_MAX_BYTES) return DESCRIPTION_TOO_LONG;
  return HAS_SIGNS.test(description) ? "YouTube does not allow < or > in a description. Remove them to save." : null;
}

export const CONNECT_YOUTUBE = "Connect YouTube to post there.";
export const YOUTUBE_NOT_AVAILABLE = "Connecting YouTube is not available yet.";

/** The channel's own answer about children (null: nobody gave one), or why there is none to show. */
export type ChannelAnswer = boolean | null | "loading" | "failed" | "not_connected" | "not_available";

const NO_CHANNEL_ANSWER: Record<Extract<ChannelAnswer, string>, string | undefined> = {
  loading: undefined,
  failed: "Your channel's answer did not load.",
  not_connected: CONNECT_YOUTUBE,
  not_available: YOUTUBE_NOT_AVAILABLE,
};

/** The line under "Made for kids". */
export function madeForKidsLine(post: boolean | null, channel: ChannelAnswer): string | undefined {
  if (post !== null) return typeof channel === "boolean" && channel !== post ? "Changed for this post." : "For this post only.";
  if (typeof channel === "string") return NO_CHANNEL_ANSWER[channel];
  return channel === null
    ? "YouTube needs an answer. Choose Yes if children are the main audience."
    : "From your answer for this channel.";
}

/** The answer that counts for a post that is not out: its own, else the channel's, else none. */
export function answerForKids(post: boolean | null, channel: ChannelAnswer): boolean | null {
  return post ?? (typeof channel === "boolean" ? channel : null);
}

/** "Public. Not made for kids. Marked as altered or synthetic." An open question is left out. */
export function choicesLine(content: ShortContent, madeForKids: boolean | null | undefined): string {
  return [
    `${VISIBILITY_LABELS[content.visibility]}.`,
    typeof madeForKids === "boolean" ? (madeForKids ? "Made for kids." : "Not made for kids.") : null,
    content.altered_content ? "Marked as altered or synthetic." : null,
  ]
    .filter(Boolean)
    .join(" ");
}

/** Under "Published ...": who can watch it, and that it may not show yet. */
export function publishedNotes(state: CampaignPostFormatState): string[] {
  if (state.post_format !== "short") return [];
  const { visibility } = shortContent(state);
  const who =
    visibility === "public"
      ? null
      : `${VISIBILITY_LINES[visibility]}${visibility === "private" ? " The link asks you to sign in." : ""}`;
  return [state.still_processing ? STILL_PROCESSING : null, who].filter((line): line is string => line !== null);
}

/**
 * YouTube refused the video that is on this post: it cannot go out again, and
 * the card says why once, in its alert.
 */
export function refusedOnPost(state: CampaignPostFormatState): boolean {
  return state.refused_video?.on_post === true;
}
