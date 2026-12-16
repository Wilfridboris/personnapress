import type { ComponentType } from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion';
import { CalendarClock, FileText, NotebookPen, Scissors, type LucideProps } from 'lucide-react';
import type { Format } from '../formats';
import { S1_COPY, T } from '../shotList';
import { color, EASE, font } from '../tokens';

const curve = Easing.bezier(...EASE);
const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const;

/** Rise and fade in over `len` frames from `at`. */
function enter(frame: number, at: number, len = 14) {
  return interpolate(frame, [at, at + len], [0, 1], { ...clamp, easing: curve });
}

const ICONS: ComponentType<LucideProps>[] = [FileText, Scissors, CalendarClock, NotebookPen];

/** Where each tool card lands in the pile (offset from centre in px at master size) and its tilt. */
const PILE = [
  { x: -330, y: -40, r: -6 },
  { x: -110, y: 10, r: 3 },
  { x: 110, y: -30, r: -2 },
  { x: 330, y: 20, r: 5 },
];

/**
 * S1, the problem: on Paper, "You have the ideas. Not the hours." in
 * Playfair, then four generic tool cards (writing, clips, scheduling, a notes
 * doc) drop into a messy pile under "Four tools, none of them in your voice."
 * Frame 0 is plain Paper, the same ground the film ends on.
 */
export function S1Problem({ format }: { format: Format }) {
  const frame = useCurrentFrame();
  const phone = format === 'phone';
  const headline = phone ? 92 : 104;

  const a = enter(frame, T.lineA.from);
  const b = enter(frame, T.lineB.from);
  const linesOut = interpolate(frame, [T.lineA.to - 10, T.lineA.to], [1, 0], clamp);

  const line2 = enter(frame, T.cardsLine.from);
  const sceneOut = interpolate(frame, [T.voice.from, T.voice.from + 10], [1, 0], clamp);

  return (
    <AbsoluteFill style={{ background: color.paper, opacity: sceneOut }}>
      {frame < T.lineA.to && (
        <AbsoluteFill
          style={{
            justifyContent: 'center',
            alignItems: 'center',
            flexDirection: 'column',
            fontFamily: font.display,
            fontWeight: 700,
            fontSize: headline,
            lineHeight: 1.1,
            letterSpacing: '-0.02em',
            color: color.ink,
            opacity: linesOut,
            textAlign: 'center',
            padding: '0 80px',
          }}
        >
          <div style={{ opacity: a, transform: `translateY(${(1 - a) * 18}px)` }}>{S1_COPY.lineA}</div>
          <div style={{ opacity: b, transform: `translateY(${(1 - b) * 18}px)`, position: 'relative' }}>
            {S1_COPY.lineB}
            <div
              style={{
                position: 'absolute',
                left: '8%',
                right: '8%',
                bottom: '0.04em',
                height: '0.12em',
                background: color.highlighter,
                zIndex: -1,
                transformOrigin: 'left',
                transform: `scaleX(${enter(frame, T.lineB.from + 14, 16)})`,
              }}
            />
          </div>
        </AbsoluteFill>
      )}

      {frame >= T.cards.from && (
        <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center' }}>
          <div
            style={{
              position: 'absolute',
              top: phone ? 250 : 150,
              left: 0,
              right: 0,
              textAlign: 'center',
              fontFamily: font.display,
              fontWeight: 700,
              fontSize: phone ? 64 : 72,
              lineHeight: 1.12,
              letterSpacing: '-0.02em',
              color: color.ink,
              padding: '0 80px',
              opacity: line2,
              transform: `translateY(${(1 - line2) * 14}px)`,
            }}
          >
            {S1_COPY.cardsLine}
          </div>
          {S1_COPY.cards.map((label, i) => {
            const at = T.cards.from + i * 8;
            const p = interpolate(frame, [at, at + 16], [0, 1], { ...clamp, easing: curve });
            const spot = PILE[i];
            const scale = phone ? 0.72 : 1;
            const x = phone ? (i % 2 ? 150 : -150) : spot.x;
            const y = phone ? (i < 2 ? -40 : 260) + spot.y : spot.y + 90;
            const Icon = ICONS[i];
            return (
              <div
                key={label}
                style={{
                  position: 'absolute',
                  width: 300,
                  height: 220,
                  left: '50%',
                  top: '50%',
                  marginLeft: -150,
                  marginTop: -110,
                  background: color.white,
                  border: `2px solid ${color.ink}`,
                  boxShadow: `8px 8px 0 ${color.ink}`,
                  padding: 26,
                  boxSizing: 'border-box',
                  fontFamily: font.body,
                  color: color.ink,
                  opacity: p,
                  transform: `translate(${x}px, ${y - (1 - p) * 120}px) rotate(${spot.r * p}deg) scale(${scale})`,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 14, fontSize: 26, fontWeight: 600 }}>
                  <Icon size={30} strokeWidth={2} aria-hidden />
                  {label}
                </div>
                {[0.92, 0.7, 0.82].map((w, j) => (
                  <div
                    key={j}
                    style={{ marginTop: j ? 14 : 30, height: 12, width: `${w * 100}%`, background: color.border }}
                  />
                ))}
              </div>
            );
          })}
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
}
