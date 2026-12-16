import { Easing, interpolate, useCurrentFrame } from 'remotion';
import type { Format } from '../formats';
import { color, EASE, font } from '../tokens';

export type CaptionSpec = {
  from: number;
  to: number;
  text: string;
  /** At most one key word, underlined in Highlighter. Must appear in `text`. */
  mark?: string;
  /** Formats where the card sits at the top, when the scene's subject is at the bottom of the frame. */
  top?: Format[];
};

const IN = 9;
const OUT = 7;

const LOOK: Record<Format, { size: number; maxWidth: number; inset: number; bottom: number }> = {
  master: { size: 42, maxWidth: 900, inset: 88, bottom: 84 },
  phone: { size: 50, maxWidth: 900, inset: 56, bottom: 72 },
};

/**
 * One caption at a time: an Ink card with Paper text in Inter 600,
 * bottom-left (top-left in the formats listed in `top`). Enters over 9 frames (opacity and a 12px rise), leaves over 7.
 * The marked word carries a Highlighter underline that draws in after the card.
 */
export function Caption({ spec, format }: { spec: CaptionSpec; format: Format }) {
  const frame = useCurrentFrame();
  if (frame < spec.from || frame >= spec.to) return null;
  const look = LOOK[format];
  const enter = interpolate(frame, [spec.from, spec.from + IN], [0, 1], {
    extrapolateRight: 'clamp',
    easing: Easing.bezier(...EASE),
  });
  const leave = interpolate(frame, [spec.to - OUT, spec.to], [1, 0], { extrapolateLeft: 'clamp' });
  const underline = interpolate(frame, [spec.from + IN, spec.from + IN + 12], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
    easing: Easing.bezier(...EASE),
  });

  const at = spec.mark ? spec.text.indexOf(spec.mark) : -1;
  const parts =
    at >= 0 && spec.mark
      ? [spec.text.slice(0, at), spec.mark, spec.text.slice(at + spec.mark.length)]
      : [spec.text, '', ''];

  return (
    <div
      style={{
        position: 'absolute',
        left: look.inset,
        ...(spec.top?.includes(format) ? { top: look.bottom } : { bottom: look.bottom }),
        maxWidth: look.maxWidth,
        fontSize: look.size,
        background: color.ink,
        color: color.paper,
        padding: '22px 30px 24px',
        fontFamily: font.body,
        fontWeight: 600,
        lineHeight: 1.22,
        letterSpacing: '-0.015em',
        opacity: Math.min(enter, leave),
        transform: `translateY(${(1 - enter) * 12}px)`,
        boxShadow: '6px 6px 0 rgba(17,17,17,0.18)',
      }}
    >
      {parts[0]}
      {parts[1] && (
        <span style={{ position: 'relative', display: 'inline-block' }}>
          {parts[1]}
          <span
            style={{
              position: 'absolute',
              left: 0,
              bottom: '0.02em',
              height: '0.14em',
              width: `${underline * 100}%`,
              background: color.highlighter,
            }}
          />
        </span>
      )}
      {parts[2]}
    </div>
  );
}
