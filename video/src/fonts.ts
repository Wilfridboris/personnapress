import { continueRender, delayRender, staticFile } from 'remotion';

/**
 * Registers the brand fonts from `public/fonts/` (latin subsets of Inter and
 * Playfair Display, OFL, see `public/fonts/OFL.txt`). Nothing loads from the
 * web. Rendering waits until both faces are ready.
 */
const FACES: { family: string; file: string; weight: string }[] = [
  { family: 'Playfair Display', file: 'fonts/PlayfairDisplay-Variable-latin.woff2', weight: '400 900' },
  { family: 'Inter', file: 'fonts/Inter-Variable-latin.woff2', weight: '100 900' },
];

let started = false;

export function loadBrandFonts(): void {
  if (started || typeof document === 'undefined') return;
  started = true;
  const handle = delayRender('Loading brand fonts');
  Promise.all(
    FACES.map((f) => {
      const face = new FontFace(f.family, `url('${staticFile(f.file)}') format('woff2')`, {
        weight: f.weight,
        style: 'normal',
      });
      return face.load().then((loaded) => document.fonts.add(loaded));
    }),
  )
    .then(() => continueRender(handle))
    .catch((err: unknown) => {
      console.error('Brand fonts failed to load', err);
      continueRender(handle);
    });
}
