import { AbsoluteFill } from 'remotion';
import { color, font } from '../tokens';

/**
 * The featured image of the seeded Campaign waiting for approval (an
 * Instagram post needs one). `scripts/make-recording.mjs` renders it to
 * `out/demo-cover.png`; the seed uploads it to local storage.
 */
export const COVER = { width: 1200, height: 675 } as const;

export function DemoCover() {
  return (
    <AbsoluteFill style={{ background: color.paper, padding: '90px 100px', justifyContent: 'space-between' }}>
      <div>
        <div style={{ width: 90, height: 12, background: color.highlighter, marginBottom: 44 }} />
        <div
          style={{
            fontFamily: font.display,
            fontWeight: 700,
            fontSize: 76,
            lineHeight: 1.08,
            letterSpacing: '-0.02em',
            color: color.ink,
            maxWidth: 900,
          }}
        >
          Why customers go quiet in their first week
        </div>
      </div>
      <div style={{ fontFamily: font.body, fontSize: 30, fontWeight: 600, color: color.graphite }}>Example Advisory</div>
    </AbsoluteFill>
  );
}
