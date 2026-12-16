import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { color, font } from '../tokens';
import TALK_SPEC from './talk.json';

/**
 * A fictional talk recording for the clip review scene (S4). It is not in
 * the film itself: `scripts/make-recording.mjs` renders it to
 * `out/demo-recording.mp4`, the seed fingerprints that file and stores a
 * matching transcript, and the capture opens it in the recording page.
 *
 * The script, its timing (words spread evenly between `leadSeconds` and
 * `tailSeconds` before the end) and the file format all come from
 * `talk.json`, which the seed reads too, so the slides and the stored
 * transcript cannot drift apart.
 */
export const RECORDING = {
  seconds: TALK_SPEC.seconds,
  fps: TALK_SPEC.fps,
  width: TALK_SPEC.width,
  height: TALK_SPEC.height,
  fileName: TALK_SPEC.fileName,
} as const;

const WORDS = TALK_SPEC.talk.split(' ');
const LEAD = TALK_SPEC.leadSeconds;
const TAIL = TALK_SPEC.tailSeconds;
const SPAN = (RECORDING.seconds - LEAD - TAIL) / WORDS.length;

/** Slide headings and the word each one starts on. */
const SLIDES: { title: string; from: string }[] = [
  { title: 'Customers decide in week one', from: 'Most' },
  { title: 'Keep the one setup step that matters', from: 'Look' },
  { title: 'Rewrite the welcome email', from: 'Then' },
  { title: 'Talk to every new account', from: 'Finally,' },
  { title: 'Start with the first week', from: 'You' },
];
const SLIDE_START = SLIDES.map((s, i) => {
  const at = WORDS.indexOf(s.from);
  if (at < 0) throw new Error(`DemoRecording: slide "${s.title}" starts on "${s.from}", which is not in talk.json`);
  return i === 0 ? 0 : LEAD + at * SPAN;
});

export function DemoRecording() {
  const frame = useCurrentFrame();
  const t = frame / RECORDING.fps;
  let index = 0;
  for (let i = 0; i < SLIDES.length; i++) if (t >= SLIDE_START[i]) index = i;
  const since = t - SLIDE_START[index];
  const fade = index === 0 ? 1 : interpolate(since, [0, 0.4], [0, 1], { extrapolateRight: 'clamp' });
  // A slow sway and a small nod so the presenter is not a frozen frame.
  const sway = Math.sin(t * 0.9) * 10;
  const nod = Math.sin(t * 2.3) * 3;

  return (
    <AbsoluteFill style={{ background: color.paper, flexDirection: 'row' }}>
      <div style={{ width: 500, height: '100%', background: color.paperDeep, position: 'relative', overflow: 'hidden' }}>
        <div
          style={{
            position: 'absolute',
            left: 250 - 210 + sway,
            bottom: -60,
            width: 420,
            height: 300,
            borderRadius: '210px 210px 40px 40px',
            background: color.graphite,
          }}
        />
        <div
          style={{
            position: 'absolute',
            left: 250 - 95 + sway * 1.2,
            top: 170 + nod,
            width: 190,
            height: 230,
            borderRadius: '50%',
            background: color.ink,
          }}
        />
      </div>
      <div style={{ flex: 1, padding: '96px 80px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
        <div style={{ opacity: fade }}>
          <div style={{ width: 64, height: 8, background: color.highlighter, marginBottom: 36 }} />
          <div
            style={{
              fontFamily: font.display,
              fontWeight: 700,
              fontSize: 62,
              lineHeight: 1.12,
              letterSpacing: '-0.02em',
              color: color.ink,
            }}
          >
            {SLIDES[index].title}
          </div>
        </div>
        <div style={{ fontFamily: font.body, fontSize: 24, fontWeight: 600, color: color.graphite }}>
          Example Advisory
        </div>
      </div>
    </AbsoluteFill>
  );
}
