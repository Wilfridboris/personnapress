import { interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { pointToScreen, toScreen, type Cam, type Rect } from '../camera';
import { color } from '../tokens';

const RING_GAP = 8;

/**
 * Focus: everything outside the rect sits under Paper at 55%, and a 3px Ink
 * frame sits 8px outside the element. Fades in over 10 frames, out over 8.
 * Drawn in frame px so the frame stays 3px at any zoom.
 */
export function Focus({ rect, cam, from, to }: { rect: Rect; cam: Cam; from: number; to: number }) {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  if (frame < from || frame >= to) return null;
  const opacity = Math.min(
    interpolate(frame, [from, from + 10], [0, 1], { extrapolateRight: 'clamp' }),
    interpolate(frame, [to - 8, to], [1, 0], { extrapolateLeft: 'clamp' }),
  );
  const s = toScreen(rect, cam);
  const x = s.x - RING_GAP;
  const y = s.y - RING_GAP;
  const w = s.w + RING_GAP * 2;
  const h = s.h + RING_GAP * 2;
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} style={{ position: 'absolute', inset: 0, opacity }}>
      <path
        d={`M0 0H${width}V${height}H0Z M${x} ${y}H${x + w}V${y + h}H${x}Z`}
        fill={color.paper}
        fillOpacity={0.55}
        fillRule="evenodd"
      />
      <rect x={x} y={y} width={w} height={h} fill="none" stroke={color.ink} strokeWidth={3} />
    </svg>
  );
}

const PRESS_FRAMES = 16;

/**
 * Marks a press without a drawn cursor (nothing is clicked in the app): a
 * 44px Highlighter disc with an Ink ring that scales 1.3 to 1.0 and fades in
 * and out over 16 frames.
 */
export function PressRing({ at, p, cam }: { at: number; p: { x: number; y: number }; cam: Cam }) {
  const frame = useCurrentFrame();
  if (frame < at || frame >= at + PRESS_FRAMES) return null;
  const t = frame - at;
  const scale = interpolate(t, [0, PRESS_FRAMES], [1.3, 1]);
  const opacity = interpolate(t, [0, PRESS_FRAMES / 2, PRESS_FRAMES], [0, 1, 0]);
  const c = pointToScreen(p, cam);
  const size = 44;
  return (
    <div
      style={{
        position: 'absolute',
        left: c.x - size / 2,
        top: c.y - size / 2,
        width: size,
        height: size,
        boxSizing: 'border-box',
        borderRadius: '50%',
        border: `3px solid ${color.ink}`,
        background: 'rgba(255, 241, 184, 0.55)',
        transform: `scale(${scale})`,
        opacity,
      }}
    />
  );
}
