/**
 * PersonPress brand tokens, copied from the `@theme` block in
 * `frontend/app/globals.css`. The video is a separate project and cannot
 * import the app's CSS, so keep these in sync by hand.
 */
export const color = {
  paper: '#F9F9F6',
  paperDeep: '#F0F0ED',
  ink: '#111111',
  graphite: '#555555',
  highlighter: '#FFF1B8',
  border: '#E5E5E5',
  white: '#FFFFFF',
} as const;

/** Families registered in `fonts.ts` from `public/fonts/` (no web fetch). */
export const font = {
  display: "'Playfair Display', Georgia, serif",
  body: "'Inter', ui-sans-serif, system-ui, sans-serif",
} as const;

/** Every camera move and entrance uses this curve: quick start, soft landing, no overshoot. */
export const EASE: [number, number, number, number] = [0.2, 0.7, 0.2, 1];

export const FPS = 30;
/** About 41 s: S1 to S7 of the storyboard in the spec's Design Notes. */
export const DURATION = 1230;
