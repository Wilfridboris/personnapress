import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion';
import type { Format } from '../formats';
import { END_CARD, T } from '../shotList';
import { color, EASE, font } from '../tokens';
import { BrandMark } from '../ui/BrandMark';

const curve = Easing.bezier(...EASE);
const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const;

/**
 * S7: a Paper ground fades in over the calendar, the mark draws in and
 * fills, the Playfair tagline and the address rise in, then everything fades
 * so the last frames are plain Paper, the same as frame 0 (clean loop wrap).
 */
export function S7EndCard({ format }: { format: Format }) {
  const frame = useCurrentFrame();
  const phone = format === 'phone';
  const ground = interpolate(frame, [T.end.from, T.end.from + 12], [0, 1], clamp);
  const draw = interpolate(frame, [T.markDraw.from, T.markDraw.to], [0, 1], { ...clamp, easing: curve });
  const fill = interpolate(frame, [T.markFill.from, T.markFill.to], [0, 1], clamp);
  const tag = interpolate(frame, [T.tagline.from, T.tagline.from + 14], [0, 1], { ...clamp, easing: curve });
  const addr = interpolate(frame, [T.address.from, T.address.from + 12], [0, 1], { ...clamp, easing: curve });
  const out = interpolate(frame, [T.endOut.from, T.endOut.to], [1, 0], clamp);

  return (
    <AbsoluteFill style={{ background: color.paper, opacity: ground }}>
      <AbsoluteFill
        style={{
          justifyContent: 'center',
          alignItems: 'center',
          flexDirection: 'column',
          gap: phone ? 44 : 40,
          opacity: out,
          padding: '0 90px',
          textAlign: 'center',
        }}
      >
        <BrandMark size={phone ? 150 : 132} draw={draw} fill={fill} />
        <div
          style={{
            fontFamily: font.display,
            fontWeight: 700,
            fontSize: phone ? 78 : 84,
            lineHeight: 1.1,
            letterSpacing: '-0.02em',
            color: color.ink,
            opacity: tag,
            transform: `translateY(${(1 - tag) * 16}px)`,
          }}
        >
          {END_CARD.tagline}
        </div>
        <div
          style={{
            fontFamily: font.body,
            fontWeight: 600,
            fontSize: phone ? 40 : 36,
            color: color.graphite,
            letterSpacing: '0.01em',
            opacity: addr,
            transform: `translateY(${(1 - addr) * 10}px)`,
            borderBottom: `5px solid ${color.highlighter}`,
            paddingBottom: 4,
          }}
        >
          {END_CARD.address}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
}
