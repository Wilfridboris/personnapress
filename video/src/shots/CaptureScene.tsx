import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { cameraAt } from '../camera';
import { FORMATS, type Format } from '../formats';
import { XFADE, type SceneSpec } from '../shotList';
import { color } from '../tokens';
import { Camera } from '../ui/Camera';
import { Focus, PressRing } from '../ui/Overlays';
import { ShotImage } from '../ui/ShotImage';

/**
 * One capture of the real app under the keyed camera, with its optional
 * focus frame and press ring. Fades in over the previous scene for XFADE frames.
 */
export function CaptureScene({ spec, format }: { spec: SceneSpec; format: Format }) {
  const frame = useCurrentFrame();
  const fmt = FORMATS[format];
  const cam = cameraAt(frame, spec.keys[format], spec.capture.stage, fmt);
  const opacity = interpolate(frame, [spec.range.from, spec.range.from + XFADE], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return (
    <AbsoluteFill style={{ background: color.paper, opacity, overflow: 'hidden' }}>
      <Camera cam={cam} stage={spec.capture.stage}>
        <ShotImage file={spec.capture.file} stage={spec.capture.stage} targets={spec.targets} />
        {spec.veil?.wash?.[format] ? (
          <div
            style={{
              position: 'absolute',
              left: 0,
              top: 0,
              width: spec.capture.stage.w,
              height: spec.veil.y,
              background: color.paper,
              opacity: spec.veil.wash[format],
            }}
          />
        ) : null}
        {spec.veil && (
          <div
            style={{
              position: 'absolute',
              left: 0,
              top: spec.veil.y - spec.veil.h,
              width: spec.capture.stage.w,
              height: spec.veil.h,
              background: `linear-gradient(to bottom, rgba(249, 249, 246, 0), ${color.paper})`,
            }}
          />
        )}
      </Camera>
      {spec.focus && <Focus rect={spec.focus.rect} cam={cam} from={spec.focus.from} to={spec.focus.to} />}
      {spec.press && <PressRing at={spec.press.at} p={spec.press.p} cam={cam} />}
    </AbsoluteFill>
  );
}
