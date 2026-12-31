/**
 * Pure helpers behind the destination cards' unsaved post edits (s21): the
 * saved values of a format's text, whether a draft changes them, and where a
 * refused save's messages belong.
 *
 * A draft holds only what the user changed. The format caption and per-item
 * alt text save through the media PUT; Thread and Poll content through the
 * content PUT.
 */
import { countChars, overLimit } from "@/lib/platformLimits";
import { publishesAltText } from "@/lib/mediaPick";
import { descriptionError, shortContent, titleError } from "@/lib/shortPost";
import { isMediaPostFormat, isSingleVideoPostFormat } from "@/lib/types";
import type {
  CampaignPostFormatState,
  MediaSelectionItem,
  PollContent,
  ThreadContent,
} from "@/lib/types";

export interface PollDraft {
  question: string;
  options: string[];
}

export interface PostDraft {
  /** The format's post text (a media format caption, the description of a YouTube Short). */
  caption?: string;
  /** The title of a YouTube Short. */
  title?: string;
  /** Alt text per media item id. */
  slides?: Record<string, string>;
  /** Thread parts, in order. */
  thread?: string[];
  poll?: PollDraft;
}

/** Field key to message: "caption", "title", "slide-{id}", "part-{i}", "question", "choice-{i}", "general". */
export type FieldErrors = Record<string, string>;

type Content = Record<string, unknown>;

function content(state: CampaignPostFormatState): Content {
  return (state.content ?? {}) as Content;
}

/** The saved post text of a media format. */
export function savedCaption(state: CampaignPostFormatState): string {
  const caption = content(state).caption;
  return typeof caption === "string" ? caption : "";
}

/** The saved per-item text, by media item id. */
export function savedSlides(state: CampaignPostFormatState): Record<string, string> {
  const slides = content(state).slides;
  const list = Array.isArray(slides) ? (slides as { caption?: string | null }[]) : [];
  return Object.fromEntries((state.media_refs ?? []).map((id, i) => [id, list[i]?.caption ?? ""]));
}

/** The saved Thread parts; one empty part when nothing is written yet. */
export function savedThread(state: CampaignPostFormatState): string[] {
  const posts = (content(state) as Partial<ThreadContent>).posts;
  return Array.isArray(posts) && posts.length > 0 ? posts.map((p) => p?.text ?? "") : [""];
}

/** The saved Poll question and choices; two empty choices when nothing is written yet. */
export function savedPoll(state: CampaignPostFormatState): PollDraft {
  const poll = content(state) as Partial<PollContent>;
  return {
    question: typeof poll.question === "string" ? poll.question : "",
    options: Array.isArray(poll.options) && poll.options.length > 0 ? [...poll.options] : ["", ""],
  };
}

/** True when the format has a post text field saved as its caption (not a Story). */
export function hasCaption(state: CampaignPostFormatState): boolean {
  const format = state.post_format;
  if (format === "story") return false;
  if (!isMediaPostFormat(format) && !isSingleVideoPostFormat(format)) return false;
  return state.media_limits?.text_supported !== false;
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((v, i) => v === b[i]);

/** What the draft changes for the platform's current format; null when nothing. */
export function draftChanges(state: CampaignPostFormatState, draft: PostDraft | undefined): PostDraft | null {
  if (!draft) return null;
  const changes: PostDraft = {};
  const format = state.post_format;
  if (format === "thread") {
    if (draft.thread && !sameList(draft.thread, savedThread(state))) changes.thread = draft.thread;
  } else if (format === "poll") {
    const saved = savedPoll(state);
    if (draft.poll && (draft.poll.question !== saved.question || !sameList(draft.poll.options, saved.options))) {
      changes.poll = draft.poll;
    }
  } else if (isMediaPostFormat(format) || isSingleVideoPostFormat(format)) {
    if (hasCaption(state) && draft.caption !== undefined && draft.caption !== savedCaption(state)) {
      changes.caption = draft.caption;
    }
    if (format === "short" && draft.title !== undefined && draft.title !== shortContent(state).title) {
      changes.title = draft.title;
    }
    if (draft.slides && publishesAltText(state.platform, format)) {
      const saved = savedSlides(state);
      const changed = (state.media_refs ?? []).some(
        (id) => draft.slides?.[id] !== undefined && draft.slides[id] !== saved[id],
      );
      if (changed) changes.slides = draft.slides;
    }
  }
  return Object.keys(changes).length > 0 ? changes : null;
}

/**
 * The media PUT items, in the saved order, each keeping its caption: the
 * draft's alt text where given, else the saved text.
 */
export function selectionItems(
  state: CampaignPostFormatState,
  ids: string[] = state.media_refs ?? [],
  slides: Record<string, string> = {},
): MediaSelectionItem[] {
  const saved = savedSlides(state);
  return ids.map((id) => {
    const caption = slides[id] ?? saved[id] ?? "";
    return caption.trim() ? { media_item_id: id, caption } : { media_item_id: id };
  });
}

/** Errors found before sending: post text or alt text over its limit. */
export function limitErrors(state: CampaignPostFormatState, changes: PostDraft): FieldErrors {
  const errors: FieldErrors = {};
  const platform = state.platform;
  if (state.post_format === "short") {
    const title = changes.title !== undefined ? titleError(changes.title) : null;
    const caption = changes.caption !== undefined ? descriptionError(changes.caption) : null;
    return { ...(title ? { title } : {}), ...(caption ? { caption } : {}) };
  }
  if (changes.caption !== undefined) {
    const over = overLimit(platform, changes.caption);
    if (over > 0) errors.caption = `${over} character${over === 1 ? "" : "s"} over the limit. Shorten it to save.`;
  }
  if (changes.slides) {
    const max = state.media_limits?.slide_caption_max_chars;
    if (typeof max === "number") {
      for (const id of state.media_refs ?? []) {
        const text = changes.slides[id];
        if (text !== undefined && countChars(platform, text) > max) {
          errors[`slide-${id}`] = `Alt text can be at most ${max} characters. Shorten it to save.`;
        }
      }
    }
  }
  return errors;
}

/**
 * Places each message of a refused Thread or Poll save at its field. A
 * message that names no field goes to "general".
 */
export function contentFieldErrors(messages: string[], sent: PostDraft): FieldErrors {
  const errors: FieldErrors = {};
  const general: string[] = [];
  for (const message of messages) {
    const part = /^(?:Part|Thread post) (\d+)\b/.exec(message);
    const option = /option (\d+) is over/i.exec(message);
    if (part) {
      errors[`part-${Number(part[1]) - 1}`] = message;
    } else if (option) {
      errors[`choice-${Number(option[1]) - 1}`] = message;
    } else if (/question/i.test(message)) {
      errors.question = message;
    } else if (/^Each choice needs text/.test(message) && sent.poll) {
      const empty = sent.poll.options.map((o, i) => (o.trim() ? -1 : i)).filter((i) => i >= 0);
      if (empty.length === 0) general.push(message);
      for (const i of empty) errors[`choice-${i}`] = "Write this choice, or remove it.";
    } else {
      general.push(message);
    }
  }
  if (general.length > 0) errors.general = general.join(" ");
  return errors;
}

/**
 * The draft left after a save that sent `sent`: each sent field is dropped
 * only while it still holds the sent value, so text typed during the save
 * stays. Undefined when nothing is left.
 */
export function pruneSentDraft(draft: PostDraft | undefined, sent: PostDraft): PostDraft | undefined {
  if (!draft) return undefined;
  const next: PostDraft = { ...draft };
  if (sent.caption !== undefined && next.caption === sent.caption) delete next.caption;
  if (sent.title !== undefined && next.title === sent.title) delete next.title;
  if (sent.slides && next.slides) {
    const slides = { ...next.slides };
    for (const [id, text] of Object.entries(sent.slides)) {
      if (slides[id] === text) delete slides[id];
    }
    if (Object.keys(slides).length > 0) next.slides = slides;
    else delete next.slides;
  }
  if (sent.thread && next.thread && sameList(next.thread, sent.thread)) delete next.thread;
  if (
    sent.poll &&
    next.poll &&
    next.poll.question === sent.poll.question &&
    sameList(next.poll.options, sent.poll.options)
  ) {
    delete next.poll;
  }
  return Object.keys(next).length > 0 ? next : undefined;
}

/**
 * The field errors after the list field `prefix-{index}` was removed: its
 * error goes, and the errors after it move up one place, so each stays on
 * its field.
 */
export function reindexErrors(errors: FieldErrors | undefined, prefix: string, index: number): FieldErrors | undefined {
  if (!errors) return errors;
  const next: FieldErrors = {};
  const pattern = new RegExp(`^${prefix}-(\\d+)$`);
  for (const [key, message] of Object.entries(errors)) {
    const match = pattern.exec(key);
    if (!match) {
      next[key] = message;
      continue;
    }
    const at = Number(match[1]);
    if (at < index) next[key] = message;
    else if (at > index) next[`${prefix}-${at - 1}`] = message;
  }
  return next;
}

/** The Poll duration to save: the saved one, else the platform default from `format_limits`. */
export function pollDuration(state: CampaignPostFormatState): number | undefined {
  const saved = (content(state) as { duration_minutes?: unknown }).duration_minutes;
  if (typeof saved === "number" && saved > 0) return saved;
  return state.format_limits?.find((entry) => entry.post_format === "poll")?.poll?.default_duration_minutes;
}

/** True when the platform's draft changes anything for its current format. */
export function hasDraftChanges(state: CampaignPostFormatState | undefined, draft: PostDraft | undefined): boolean {
  return !!state && draftChanges(state, draft) !== null;
}
