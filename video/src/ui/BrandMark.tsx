import { color } from '../tokens';

/**
 * The PersonPress mark, from `frontend/components/brand/BrandMark.tsx`: one
 * L piece and the same piece turned 180 degrees in a 100 x 100 viewBox.
 * `draw` (0 to 1) traces the outline, `fill` (0 to 1) fades the solid in.
 */
export const BRAND_MARK_PATH = 'M0 22A22 22 0 0 1 22 0H56V22A8 8 0 0 1 48 30H36A12 12 0 0 0 24 42V62H0Z';

export function BrandMark({ size, draw, fill }: { size: number; draw: number; fill: number }) {
  return (
    <svg width={size} height={size} viewBox="-2 -2 104 104" style={{ display: 'block', overflow: 'visible' }}>
      {[0, 180].map((deg) => (
        <path
          key={deg}
          d={BRAND_MARK_PATH}
          transform={deg ? `rotate(${deg} 50 50)` : undefined}
          fill={color.ink}
          fillOpacity={fill}
          stroke={color.ink}
          strokeWidth={2}
          strokeLinejoin="round"
          pathLength={1}
          strokeDasharray="1"
          strokeDashoffset={1 - draw}
        />
      ))}
    </svg>
  );
}
