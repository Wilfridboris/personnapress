import { AbsoluteFill, useCurrentFrame } from 'remotion';
import type { Format } from './formats';
import { CAPTIONS, SCENES, T } from './shotList';
import { CaptureScene } from './shots/CaptureScene';
import { S1Problem } from './shots/S1Problem';
import { S7EndCard } from './shots/S7EndCard';
import { color } from './tokens';
import { Caption } from './ui/Caption';

const inRange = (f: number, r: { from: number; to: number }) => f >= r.from && f < r.to;

const ORDER = ['voice', 'article', 'posts', 'clips', 'approve', 'calendar'] as const;

/**
 * The whole film for one format. Layers, bottom to top: the six capture
 * scenes (each fading in over the one before), the S1 problem scene, the S7
 * end card, then the captions. Muted by design: no audio is ever added.
 */
export function Demo({ format }: { format: Format }) {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: color.paper }}>
      {ORDER.map((key) =>
        inRange(frame, SCENES[key].range) ? <CaptureScene key={key} spec={SCENES[key]} format={format} /> : null,
      )}
      {frame < T.s1.to && <S1Problem format={format} />}
      {frame >= T.end.from && <S7EndCard format={format} />}
      {CAPTIONS.map((c) => (
        <Caption key={c.from} spec={c} format={format} />
      ))}
    </AbsoluteFill>
  );
}
