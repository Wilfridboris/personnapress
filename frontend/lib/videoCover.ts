/**
 * The cover of a video post and the Trial Reel choice (Story 36-8b): the
 * JPEG made in the browser, which posts a cover can go on, and the words.
 * The server decides what a cover may be; its refusals are shown as they are.
 */
import { joinNames, legName } from "@/lib/mediaTray";
import { platformName } from "@/lib/publishReadiness";
import { isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, TrialReelChoice } from "@/lib/types";

/** The server's own limit for a cover file. */
export const COVER_MAX_BYTES = 5 * 1024 * 1024;
/** Longest side of a cover: a phone screen is 1080 by 1920. */
export const COVER_MAX_SIDE = 1920;
const COVER_QUALITY = 0.9;
/** How finely a moment can be chosen. */
export const COVER_STEP_MS = 100;
const FRAME_WAIT_MS = 10_000;
/** How long a frame may take to reach the screen after the video says it is there. */
const PAINT_WAIT_MS = 300;

export const COVER_FILE_TYPES: readonly string[] = ["image/png", "image/jpeg", "image/webp"];
const COVER_FILE_EXTENSIONS: readonly string[] = [".png", ".jpg", ".jpeg", ".webp"];
export const COVER_ACCEPT = [...COVER_FILE_TYPES, ...COVER_FILE_EXTENSIONS].join(",");

export const COVER_WRONG_TYPE = "A cover is made from a PNG, JPG or WEBP image. Choose another image.";
export const COVER_UNREADABLE = "This image could not be read. Choose another image.";
export const COVER_FRAME_FAILED = "This frame could not be read. Try another moment, or use your own image.";

/** The browser gave no canvas, or one too small for the picture. */
export const COVER_NO_ROOM =
  "This device ran out of room to make the cover. Close other tabs, or choose a smaller image.";
export const POST_OTHER_VIDEO = "This post has another video now. Choose its cover again.";
export const POST_OTHER_FORMAT = "This post has another format now, so nothing was saved.";
export const OTHER_POSTS_CHANGED =
  "The other video posts changed. Read the line under the checkbox again, then save.";
export const POSTS_NOT_READ = "The posts could not be read, so nothing was saved. Try again.";

/** "holiday.png could not be read. ...", with what happened to the cover there was. */
export const unreadableFile = (name: string, hasCover: boolean) =>
  `${name} could not be read. ${hasCover ? "Your cover has not changed. " : ""}Choose another image.`;

/** A cover that could not be made; `message` is plain language for the customer. */
export class CoverError extends Error {}

/** "0:04.2": a moment of the video, to a tenth of a second. */
export function formatMoment(ms: number): string {
  const tenths = Math.max(0, Math.floor(ms / 100));
  const whole = Math.floor(tenths / 10);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const seconds = `${String(whole % 60).padStart(2, "0")}.${tenths % 10}`;
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
}

/** One step of the frame choice: larger on a long video, so a thumb can reach every part of it. */
export function momentStep(durationSeconds: number): number {
  if (durationSeconds <= 60) return COVER_STEP_MS;
  if (durationSeconds <= 300) return 500;
  return durationSeconds <= 1800 ? 1000 : 5000;
}

/** The last moment that can be chosen: always before the end, as the server asks. */
export function lastMoment(durationSeconds: number): number {
  const total = durationSeconds * 1000;
  if (!Number.isFinite(total) || total <= 0) return 0;
  return Math.max(0, (Math.ceil(Math.round(total) / COVER_STEP_MS) - 1) * COVER_STEP_MS);
}

// The JPEG

function toBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}

/** `source` as a JPEG of at most 5 MB: smaller, then plainer, until it fits. One canvas, emptied after. */
async function drawJpeg(source: CanvasImageSource, width: number, height: number): Promise<Blob> {
  if (!width || !height) throw new Error("no picture");
  const fit = Math.min(1, COVER_MAX_SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  try {
    for (const [scale, quality] of [[1, COVER_QUALITY], [1, 0.75], [0.75, 0.75], [0.5, 0.75], [0.25, 0.6]]) {
      canvas.width = Math.max(1, Math.round(width * fit * scale));
      canvas.height = Math.max(1, Math.round(height * fit * scale));
      const context = canvas.getContext("2d");
      if (!context) throw new CoverError(COVER_NO_ROOM);
      // A JPEG has no transparency: what is see-through becomes white, not black.
      context.fillStyle = "#FFFFFF";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(source, 0, 0, canvas.width, canvas.height);
      const blob = await toBlob(canvas, quality);
      if (!blob) throw new CoverError(COVER_NO_ROOM);
      if (blob.size <= COVER_MAX_BYTES) return blob;
    }
    throw new CoverError(COVER_NO_ROOM);
  } finally {
    // Phones keep the memory of a canvas until its size is zero.
    canvas.width = 0;
    canvas.height = 0;
  }
}

const asCoverError = (err: unknown, message: string) => (err instanceof CoverError ? err : new CoverError(message));

/** The customer's PNG, JPG or WEBP as a JPEG. */
export async function imageToCover(file: File): Promise<Blob> {
  const name = file.name.toLowerCase();
  if (!COVER_FILE_TYPES.includes(file.type) && !COVER_FILE_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    throw new CoverError(COVER_WRONG_TYPE);
  }
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return await drawJpeg(image, image.naturalWidth, image.naturalHeight);
  } catch (err) {
    throw asCoverError(err, COVER_UNREADABLE);
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** Resolves once the frame the video was sent to is on screen. */
function frameShown(video: HTMLVideoElement): Promise<void> {
  const shown = () => !video.seeking && video.readyState >= 2;
  if (shown()) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const events = ["seeked", "loadeddata", "canplay"] as const;
    const stop = () => {
      clearTimeout(timer);
      events.forEach((name) => video.removeEventListener(name, check));
      video.removeEventListener("error", fail);
    };
    const check = () => {
      if (!shown()) return;
      stop();
      resolve();
    };
    const fail = () => {
      stop();
      reject(new Error("no frame"));
    };
    const timer = setTimeout(fail, FRAME_WAIT_MS);
    events.forEach((name) => video.addEventListener(name, check));
    video.addEventListener("error", fail);
  });
}

/** Resolves once the frame is painted: right after a seek a video can still hold the frame before it. */
function framePainted(video: HTMLVideoElement): Promise<void> {
  if (typeof video.requestVideoFrameCallback !== "function") return Promise.resolve();
  return new Promise((resolve) => {
    // A frame painted before this call is not told again, so the wait is short.
    const timer = setTimeout(resolve, PAINT_WAIT_MS);
    video.requestVideoFrameCallback(() => {
      clearTimeout(timer);
      resolve();
    });
  });
}

/** The frame the video shows, as a JPEG. */
export async function frameToCover(video: HTMLVideoElement): Promise<Blob> {
  try {
    await frameShown(video);
    await framePainted(video);
    return await drawJpeg(video, video.videoWidth, video.videoHeight);
  } catch (err) {
    // Also a video the server gave no permission to read (a tainted canvas).
    throw asCoverError(err, COVER_FRAME_FAILED);
  }
}

// The posts a cover can go on

export interface OtherVideoPosts {
  /** Video posts that take the cover now. */
  takes: CampaignPostFormatState[];
  /** Video posts whose platform takes a cover, but that have no video yet. */
  empty: string[];
  /** Names of the video posts whose platform has no cover. */
  without: string[];
}

/** The Campaign's other video posts that can still change, split by whether they take a cover. */
export function otherVideoPosts(
  states: readonly CampaignPostFormatState[],
  platform: string,
  videoIds: ReadonlySet<string>,
): OtherVideoPosts {
  const out: OtherVideoPosts = { takes: [], empty: [], without: [] };
  for (const state of states) {
    const refs = state.media_refs ?? [];
    const showsVideo =
      isSingleVideoPostFormat(state.post_format) ||
      (state.post_format === "story" && !!refs[0] && videoIds.has(refs[0]));
    if (state.platform === platform || !showsVideo || state.included === false) continue;
    if (state.locked || state.status === "published" || state.publish_activity?.in_flight) continue;
    if (!state.takes_cover) out.without.push(legName(state.platform, state.post_format));
    else if (refs.length > 0) out.takes.push(state);
    else out.empty.push(legName(state.platform, state.post_format));
  }
  return out;
}

/** The name of a post: "X Video". */
export const postName = (state: Pick<CampaignPostFormatState, "platform" | "post_format">) =>
  legName(state.platform, state.post_format);

/**
 * What the cover does to the other video posts, only what applies: "Also goes
 * on X Video and LinkedIn Video. LinkedIn Video shows a different video. This
 * replaces the cover X Video has now. Facebook Reel does not take a cover."
 * `coverId` is the cover when it is one the Campaign has already.
 */
export function applyToAllHint(
  { takes, empty, without }: OtherVideoPosts,
  videoId: string,
  coverId: string | null = null,
): string {
  const different = takes.filter((state) => state.media_refs?.[0] !== videoId).map(postName);
  const replaced = takes
    .filter((state) => coverSource(state) && (!coverId || state.cover_media_id !== coverId))
    .map(postName);
  const many = (names: string[]) => names.length > 1;
  return [
    `Also goes on ${joinNames(takes.map(postName))}.`,
    different.length && `${joinNames(different)} ${many(different) ? "show" : "shows"} a different video.`,
    replaced.length &&
      `This replaces the ${many(replaced) ? "covers" : "cover"} ${joinNames(replaced)} ${many(replaced) ? "have" : "has"} now.`,
    empty.length &&
      `${joinNames(empty)} ${many(empty) ? "have no video yet, so they get" : "has no video yet, so it gets"} no cover.`,
    without.length && `${joinNames(without)} ${many(without) ? "do" : "does"} not take a cover.`,
  ]
    .filter(Boolean)
    .join(" ");
}

// Words

/**
 * "Frame at 0:04.2", "Frame of pruning.mp4" (a frame of another video), or
 * "Your image"; null when no cover is chosen. `imageName` is the name the
 * cover's image has in Media.
 */
export function coverSource(
  state: Pick<CampaignPostFormatState, "cover_media_id" | "cover_offset_ms">,
  imageName?: string | null,
): string | null {
  if (typeof state.cover_offset_ms === "number") return `Frame at ${formatMoment(state.cover_offset_ms)}`;
  if (!state.cover_media_id) return null;
  const from = imageName?.match(/^Frame at [\d:.]+ of (.+)$/)?.[1];
  return from ? `Frame of ${from}` : "Your image";
}

export const COVER_REMOVED = "The cover was removed because the video changed. Choose a new one if you want.";
/** The same in the week plan, where a cover cannot be chosen. */
export const COVER_REMOVED_IN_PLAN =
  "The cover was removed because the video changed. You can choose a new one on the Campaign page.";

/** True when a save took the cover away: the post had one, and the answer has none. */
export function lostCover(before: CampaignPostFormatState, after: CampaignPostFormatState | null | undefined): boolean {
  return !!after && coverSource(before) !== null && coverSource(after) === null;
}

/** What a format switch takes from a video post, as a sentence; null when it takes nothing. */
export function switchLoses(state: CampaignPostFormatState | null | undefined): string | null {
  const cover = !!state && coverSource(state) !== null;
  if (!cover && !state?.trial) return null;
  const lost = [cover && "the cover", state?.trial && "the Trial Reel choice"].filter(Boolean).join(" and ");
  return `Switching format removes ${lost}.`;
}

/** The warning under a cover of another shape; null when it fits every post it goes on. */
export function shapeWarning(
  noun: "image" | "video",
  platform: string,
  cropped: boolean,
  otherPosts: string[],
): string | null {
  const name = platformName(platform);
  const others = joinNames(otherPosts);
  if (cropped) {
    const own = `This ${noun} is not the same shape as the post. ${name} may cut it to what you see here.`;
    return others ? `${own} It may also be cut on ${others}.` : own;
  }
  return others ? `This ${noun} is not the same shape as ${others}, so it may be cut there.` : null;
}

/** Names of a cover's image in Media, so it is not taken for one of the post images. */
export const frameName = (ms: number, from: string) => `Frame at ${formatMoment(ms)} of ${from}`;
export const ownImageName = (from: string) => `Cover for ${from}`;
/** The name an image takes over from the cover it replaces: it is not that frame. */
export const replacedCoverName = (name: string) => name.replace(/^Frame at [\d:.]+ of /, ownImageName(""));

/**
 * The alt text an image may be published with: a cover's working name or a
 * file name describes nothing, so it counts as no alt text and the customer is asked.
 */
export function publicAlt(alt: string | null | undefined): string {
  const text = alt?.trim() ?? "";
  const working = /^(Frame at [\d:.]+ of |Cover for )/.test(text) || /\.(png|jpe?g|webp|gif|heic|mp4|mov|m4v|webm)$/i.test(text);
  return working ? "" : text;
}

export const coverLeftOut = (platform: string) => `Posted without your cover. ${platformName(platform)} picked one instead.`;
export const TRIAL_AUDIENCE = "Shown to people who do not follow you.";
export const TRIAL_HINT = `${TRIAL_AUDIENCE} Your followers do not get it until it is shared with everyone.`;
export const TRIAL_WHO_CAN =
  "Instagram allows this on public accounts with enough followers. If yours cannot use it yet, nothing is posted and the post says why.";

export const TRIAL_CHOICES: { value: TrialReelChoice; label: string; hint: string }[] = [
  {
    value: "manual",
    label: "I share it with everyone myself, in Instagram",
    hint: "Until you do, your followers do not get it.",
  },
  {
    value: "auto",
    label: "Instagram shares it if it does well",
    hint: "Instagram decides from its views in the first 72 hours.",
  },
];

/** Before it is posted: who shares the trial with everyone. */
export const TRIAL_PLANNED: Record<TrialReelChoice, string> = {
  manual: "You share it with everyone yourself, in Instagram.",
  auto: "Instagram shares it with everyone if it does well.",
};

/** After it is posted. PersonPress never learns whether a trial was shared, so no line says it was. */
export const TRIAL_POSTED: Record<TrialReelChoice, string> = {
  manual: "Shown to people who do not follow you until you share it with everyone in the Instagram app.",
  auto: "Shown first to people who do not follow you. Instagram shares it with everyone if it does well in its first 72 hours.",
};
