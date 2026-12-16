import type { ReactNode } from 'react';
import type { Cam, Stage } from '../camera';

/**
 * Lays its children out in the capture's CSS px space and applies the camera:
 * uniform scale and translate only (spec 3.1). Overlays that must stay crisp
 * at any zoom (veil, ring, press ring) are drawn outside, in frame px, with
 * `toScreen`.
 */
export function Camera({ cam, stage, children }: { cam: Cam; stage: Stage; children: ReactNode }) {
  return (
    <div
      style={{
        position: 'absolute',
        left: 0,
        top: 0,
        width: stage.w,
        height: stage.h,
        transformOrigin: '0 0',
        transform: `translate(${cam.tx}px, ${cam.ty}px) scale(${cam.k})`,
      }}
    >
      {children}
    </div>
  );
}
