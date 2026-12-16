import { Easing, interpolate } from 'remotion';
import { EASE } from './tokens';
import type { FormatSpec } from './formats';

/** A camera keyframe: at frame `f`, scale `s`, centred on CSS point (`x`, `y`) of the capture. */
export type CamKey = {
  f: number;
  s: number;
  x: number;
  y: number;
  /** Easing of the move that ends on this key. Default: the brand curve. */
  ease?: 'curve' | 'linear';
};

/** A capture's size in CSS px (the still is drawn at this size, whatever its DPR). */
export type Stage = { w: number; h: number };

export type Rect = { x: number; y: number; w: number; h: number };

/** Screen transform: screen = css * k + (tx, ty). */
export type Cam = { k: number; tx: number; ty: number };

const curve = Easing.bezier(...EASE);

/**
 * Camera state at `frame`. Moves between keys ease on the brand curve and
 * scale interpolates geometrically, so a zoom feels even. Flat 2D only. The
 * result is clamped so the still always covers the frame (never a floating
 * screenshot), which may pull the centre off the requested point near the
 * capture's edges.
 */
export function cameraAt(frame: number, keys: CamKey[], stage: Stage, fmt: FormatSpec): Cam {
  if (keys.length === 0) throw new Error('cameraAt: a scene needs at least one camera key');
  for (const key of keys) {
    if (!(key.s > 0)) throw new Error(`cameraAt: the key at frame ${key.f} has scale ${key.s}; scale must be above 0`);
  }
  let { s, x, y } = keys[0];
  const last = keys[keys.length - 1];
  if (frame >= last.f) {
    ({ s, x, y } = last);
  } else {
    for (let i = 0; i < keys.length - 1; i++) {
      const a = keys[i];
      const b = keys[i + 1];
      if (frame >= a.f && frame < b.f) {
        const t = interpolate(frame, [a.f, b.f], [0, 1], {
          easing: b.ease === 'linear' ? Easing.linear : curve,
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        s = a.s * Math.pow(b.s / a.s, t);
        x = a.x + (b.x - a.x) * t;
        y = a.y + (b.y - a.y) * t;
        break;
      }
    }
  }

  const cover = Math.max(fmt.width / stage.w, fmt.height / stage.h);
  const k = Math.max(s * fmt.base, cover);
  const hw = fmt.width / (2 * k);
  const hh = fmt.height / (2 * k);
  const cx = Math.min(Math.max(x, hw), stage.w - hw);
  const cy = Math.min(Math.max(y, hh), stage.h - hh);
  return { k, tx: fmt.width / 2 - cx * k, ty: fmt.height / 2 - cy * k };
}

export function toScreen(r: Rect, cam: Cam): Rect {
  return { x: r.x * cam.k + cam.tx, y: r.y * cam.k + cam.ty, w: r.w * cam.k, h: r.h * cam.k };
}

export function pointToScreen(p: { x: number; y: number }, cam: Cam): { x: number; y: number } {
  return { x: p.x * cam.k + cam.tx, y: p.y * cam.k + cam.ty };
}

export const centre = (r: Rect) => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });
