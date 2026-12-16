import { centre, type CamKey, type Rect, type Stage } from './camera';
import type { Format } from './formats';
import M from './measured.json';
import type { CaptionSpec } from './ui/Caption';

/**
 * The storyboard of spec-homepage-demo-video.md (Design Notes) as data:
 * frame ranges at 30 fps, captures, camera keys per format, focus rects,
 * the press ring and the captions.
 *
 * Coordinates are CSS px on the captures (1440 x 900 viewport, DPR 2).
 * Element rects come from `measured.json`, which `npm run capture` writes
 * from the live DOM, so framing follows the real layout.
 */

export const VIEWPORT: Stage = { w: M.viewport.w, h: M.viewport.h };

type Capture = { file: string; stage: Stage };

export const CAPTURES = {
  voice: { file: 'shots/voice@2x.png', stage: { w: VIEWPORT.w, h: M.voice.height } },
  article: { file: 'shots/article@2x.png', stage: { w: VIEWPORT.w, h: M.article.height } },
  posts: { file: 'shots/posts@2x.png', stage: { w: VIEWPORT.w, h: M.posts.height } },
  approve: { file: 'shots/approve@2x.png', stage: VIEWPORT },
  clips: { file: 'shots/clips@2x.png', stage: { w: VIEWPORT.w, h: M.clips.height } },
  calendar: { file: 'shots/calendar@2x.png', stage: { w: VIEWPORT.w, h: M.calendar.height } },
} satisfies Record<string, Capture>;

// ---------------------------------------------------------------------------
// Frame ranges. Each capture scene fades in over the previous one for
// `XFADE` frames, so consecutive ranges overlap by that much.

export const XFADE = 10;

export const T = {
  /** S1 problem: kinetic type, then four tool cards pile up. Frame 0 is plain Paper. */
  s1: { from: 0, to: 180 },
  lineA: { from: 10, to: 92 },
  lineB: { from: 30, to: 92 },
  cards: { from: 96, to: 180 },
  cardsLine: { from: 108, to: 180 },
  /** S2 voice tab. */
  voice: { from: 170, to: 360 },
  /** S3 campaign page: slow pan down the blog post, then down the platform cards. */
  article: { from: 350, to: 500 },
  posts: { from: 490, to: 660 },
  /** S4 clip review list. */
  clips: { from: 650, to: 840 },
  /** S5 approve bar, press ring on Approve. */
  approve: { from: 830, to: 960 },
  /** S6 calendar. */
  calendar: { from: 950, to: 1112 },
  /** S7 end card: Paper ground, the mark draws in, tagline, address, then back to Paper. */
  end: { from: 1100, to: 1230 },
  markDraw: { from: 1116, to: 1150 },
  markFill: { from: 1140, to: 1160 },
  tagline: { from: 1150, to: 1206 },
  address: { from: 1162, to: 1206 },
  /** Everything on the end card is gone by here; the last frames match frame 0. */
  endOut: { from: 1200, to: 1218 },
} as const;

/** The poster: the Campaign page whole, with its caption. Keep in sync with scripts/export-web.mjs and package.json. */
export const POSTER_FRAME = 400;

// ---------------------------------------------------------------------------
// Captions: one at a time, each on screen for at least 2 s.

export const CAPTIONS: CaptionSpec[] = [
  { from: 196, to: 354, text: 'PersonPress learns your voice from your website.', mark: 'voice' },
  { from: 376, to: 654, text: 'One idea becomes a blog post and posts for five networks.', mark: 'five' },
  { from: 676, to: 834, text: 'Upload a recording. AI suggests the clips.', mark: 'clips' },
  { from: 852, to: 954, text: 'Nothing goes live until you approve it.', mark: 'approve', top: ['master', 'phone'] },
  { from: 972, to: 1104, text: 'Approved posts publish on schedule.', mark: 'schedule' },
];

/** S1 copy and the end card copy. */
export const S1_COPY = {
  lineA: 'You have the ideas.',
  lineB: 'Not the hours.',
  cardsLine: 'Four tools, none of them in your voice.',
  cards: ['Writing app', 'Clip editor', 'Scheduler', 'Notes doc'],
};

export const END_CARD = {
  tagline: 'Publish the expertise only you have.',
  address: 'personpress.com',
};

// ---------------------------------------------------------------------------
// Camera keys, focus and press per scene. `s` is the camera scale (output px
// per CSS px over the format's base); the camera clamps so the still always
// covers the frame.

type PerFormat<V> = Record<Format, V>;

export type SceneSpec = {
  capture: Capture;
  range: { from: number; to: number };
  keys: PerFormat<CamKey[]>;
  focus?: { rect: Rect; from: number; to: number };
  press?: { at: number; p: { x: number; y: number } };
  /**
   * A Paper fade of height `h` ending at stage y `y` (CSS px), drawn over the
   * capture; `wash` (per format, 0 to 1) also lays Paper over everything above it.
   */
  veil?: { y: number; h: number; wash?: Partial<PerFormat<number>> };
  targets: { label: string; r: Rect }[];
};

export type SceneKey = 'voice' | 'article' | 'posts' | 'clips' | 'approve' | 'calendar';

const voiceTop = centre(M.voice.top);
const voiceFocus = centre(M.voice.focus);
const blog = M.article.blog;
const firstCard = centre(M.posts.first);
const lastCard = centre(M.posts.last);
const clips = centre(M.clips.view);
const button = centre(M.approve.button);
const gate = centre(M.approve.gate);
/** Master scale that fits the chip row and both buttons across the frame with a margin. */
const GATE_S = Math.min(1.3, Math.max(1, 1440 / (M.approve.gate.w + 120)));
/** Right edge of the Approve button plus a margin (CSS px). */
const approveRight = M.approve.button.x + M.approve.button.w + 24;
const week = centre(M.calendar.week);
/** Page-centre x of the content column (the app's sidebar is 240 CSS px wide). */
const contentX = 240 + (VIEWPORT.w - 240) / 2;

export const SCENES: Record<SceneKey, SceneSpec> = {
  voice: {
    capture: CAPTURES.voice,
    range: T.voice,
    keys: {
      master: [
        { f: 170, s: 1.0, x: contentX, y: 450 },
        { f: 200, s: 1.0, x: contentX, y: 450 },
        { f: 252, s: 1.3, x: voiceFocus.x, y: voiceFocus.y },
        { f: 360, s: 1.34, x: voiceFocus.x, y: voiceFocus.y + 8, ease: 'linear' },
      ],
      phone: [
        { f: 170, s: 1.5, x: voiceTop.x, y: voiceTop.y },
        { f: 200, s: 1.5, x: voiceTop.x, y: voiceTop.y },
        { f: 252, s: 1.55, x: voiceFocus.x, y: voiceFocus.y },
        { f: 360, s: 1.6, x: voiceFocus.x, y: voiceFocus.y + 8, ease: 'linear' },
      ],
    },
    focus: { rect: M.voice.focus, from: 264, to: 356 },
    targets: [
      { label: 'Brand voice heading and summary', r: M.voice.top },
      { label: 'Voice summary and writing metrics', r: M.voice.focus },
    ],
  },
  article: {
    capture: CAPTURES.article,
    range: T.article,
    keys: {
      master: [
        { f: 350, s: 1.0, x: contentX, y: 450 },
        { f: 410, s: 1.0, x: contentX, y: 450 },
        { f: 500, s: 1.12, x: blog.x + blog.w / 2, y: blog.y + blog.h / 2, ease: 'linear' },
      ],
      phone: [
        { f: 350, s: 1.35, x: blog.x + 360, y: 300 },
        { f: 410, s: 1.35, x: blog.x + 360, y: 300 },
        { f: 500, s: 1.4, x: blog.x + 360, y: blog.y + blog.h / 2, ease: 'linear' },
      ],
    },
    targets: [{ label: 'Blog post', r: M.article.blog }],
  },
  posts: {
    capture: CAPTURES.posts,
    range: T.posts,
    keys: {
      master: [
        { f: 490, s: 1.1, x: firstCard.x, y: firstCard.y },
        { f: 660, s: 1.1, x: firstCard.x, y: firstCard.y + (lastCard.y - firstCard.y) * 0.55, ease: 'linear' },
      ],
      phone: [
        { f: 490, s: 1.45, x: M.posts.first.x + 360, y: firstCard.y },
        { f: 660, s: 1.45, x: M.posts.first.x + 360, y: firstCard.y + (lastCard.y - firstCard.y) * 0.55, ease: 'linear' },
      ],
    },
    targets: [
      { label: 'X post card', r: M.posts.first },
      { label: 'Threads post card', r: M.posts.last },
    ],
  },
  clips: {
    capture: CAPTURES.clips,
    range: T.clips,
    keys: {
      master: [
        { f: 650, s: 1.0, x: contentX, y: 450 },
        { f: 680, s: 1.0, x: contentX, y: 450 },
        { f: 732, s: 1.2, x: clips.x, y: clips.y },
        { f: 840, s: 1.24, x: clips.x, y: clips.y + 6, ease: 'linear' },
      ],
      phone: [
        { f: 650, s: 1.5, x: M.clips.list.x + 420, y: clips.y },
        { f: 680, s: 1.5, x: M.clips.list.x + 420, y: clips.y },
        { f: 732, s: 1.8, x: M.clips.list.x + 300, y: clips.y },
        { f: 840, s: 1.85, x: M.clips.list.x + 300, y: clips.y + 6, ease: 'linear' },
      ],
    },
    focus: { rect: M.clips.list, from: 742, to: 836 },
    targets: [{ label: 'Suggested clips', r: M.clips.list }],
  },
  approve: {
    capture: CAPTURES.approve,
    range: T.approve,
    keys: {
      // Wide on the page, then in on the bar: the chip row, Reject and Approve fill the
      // width, pinned to the bottom edge, with the article above (the clamp holds y).
      master: [
        { f: 830, s: 1.0, x: 720, y: 450 },
        { f: 850, s: 1.0, x: 720, y: 450 },
        { f: 890, s: GATE_S, x: gate.x, y: VIEWPORT.h },
        { f: 960, s: GATE_S * 1.03, x: gate.x, y: VIEWPORT.h, ease: 'linear' },
      ],
      // The 4:5 frame is too narrow for the whole bar: hold its right end (last chips, Reject, Approve).
      phone: [
        { f: 830, s: 1.5, x: approveRight - 360, y: VIEWPORT.h },
        { f: 850, s: 1.5, x: approveRight - 360, y: VIEWPORT.h },
        { f: 890, s: 1.8, x: approveRight - 300, y: VIEWPORT.h },
        { f: 960, s: 1.85, x: approveRight - 292, y: VIEWPORT.h, ease: 'linear' },
      ],
    },
    focus: { rect: M.approve.button, from: 892, to: 956 },
    press: { at: 904, p: button },
    // Article text runs under the bar's top edge: fade it into Paper so no line reads as cut.
    // On the phone cut the frame is narrow and article lines run off its left edge: wash them back.
    veil: { y: M.approve.bar.y, h: 56, wash: { phone: 0.9 } },
    targets: [
      { label: 'Approval bar', r: M.approve.bar },
      { label: 'Platform chips', r: M.approve.chips },
      { label: 'Approve', r: M.approve.button },
    ],
  },
  calendar: {
    capture: CAPTURES.calendar,
    range: T.calendar,
    keys: {
      master: [
        { f: 950, s: 1.0, x: contentX, y: 450 },
        { f: 980, s: 1.0, x: contentX, y: 450 },
        { f: 1030, s: 1.3, x: week.x, y: week.y },
        { f: 1112, s: 1.34, x: week.x, y: week.y + 4, ease: 'linear' },
      ],
      phone: [
        { f: 950, s: 1.5, x: week.x, y: week.y },
        { f: 980, s: 1.5, x: week.x, y: week.y },
        { f: 1030, s: 1.65, x: week.x, y: week.y },
        { f: 1112, s: 1.7, x: week.x, y: week.y + 4, ease: 'linear' },
      ],
    },
    focus: { rect: M.calendar.week, from: 1040, to: 1104 },
    targets: [{ label: 'Scheduled posts', r: M.calendar.week }],
  },
};
