// Encodes the homepage files from the rendered master and copies them into
// the frontend:
//
//   frontend/public/videos/personpress-demo-16x9.mp4      H.264, 1280x720, no audio, under 4 MB
//   frontend/public/images/landing/personpress-demo-poster.png   1280x720
//
//   node scripts/export-web.mjs      (from video/, after `npm run render:master`)
//
// Uses Remotion's bundled ffmpeg (libx264); nothing is downloaded.

import { copyFileSync, existsSync, mkdirSync, rmSync, readdirSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { npx } from './lib/run.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'out');
const MASTER = join(OUT, 'personpress-demo-16x9.mp4');
const WEB = join(OUT, 'personpress-demo-16x9-web.mp4');
const POSTER = join(OUT, 'personpress-demo-poster-1280.png');
const FRONTEND = join(ROOT, '..', 'frontend', 'public');
const VIDEO_DEST = join(FRONTEND, 'videos', 'personpress-demo-16x9.mp4');
const POSTER_DEST = join(FRONTEND, 'images', 'landing', 'personpress-demo-poster.png');

const BUDGET = 4 * 1024 * 1024;
/** Tried in order until the file fits the budget. */
const BITRATES_KBPS = [720, 620, 520, 440];
/** Keep in sync with POSTER_FRAME in src/shotList.ts. */
const POSTER_FRAME = 400;
const NUL = process.platform === 'win32' ? 'NUL' : '/dev/null';

/**
 * Remotion's intermediates are full range (yuvj420p, BT.601). Browsers expect
 * limited range BT.709, so convert and tag it, at 1280x720.
 */
const FILTER = [
  '-vf',
  'scale=1280:720:flags=lanczos:in_range=pc:out_range=tv:in_color_matrix=bt601:out_color_matrix=bt709,format=yuv420p',
  '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
];

const ffmpeg = (...args) => npx(['remotion', 'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', ...args], ROOT);
const removePassLogs = () => {
  for (const f of readdirSync(OUT)) if (/^x264-web.*\.log(\.mbtree)?(\.temp)?$/.test(f)) rmSync(join(OUT, f), { force: true });
};

if (!existsSync(MASTER)) {
  console.error('out/personpress-demo-16x9.mp4 is missing. Run `npm run render:master` first.');
  process.exit(1);
}

let size = Infinity;
try {
  for (const kbps of BITRATES_KBPS) {
    const args = [
      '-i', MASTER, '-an', '-c:v', 'libx264', '-profile:v', 'high', '-preset', 'slow', ...FILTER,
      '-b:v', `${kbps}k`, '-g', '60', '-keyint_min', '60', '-sc_threshold', '0',
      '-passlogfile', join(OUT, 'x264-web'),
    ];
    ffmpeg(...args, '-pass', '1', '-f', 'mp4', NUL);
    ffmpeg(...args, '-pass', '2', '-movflags', '+faststart', WEB);
    size = statSync(WEB).size;
    console.log(`H.264 at ${kbps} kbps: ${Math.round(size / 1024)} KB`);
    if (size < BUDGET) break;
  }
} finally {
  removePassLogs();
}
if (size >= BUDGET) {
  console.error('The web encode is still over 4 MB at the lowest bitrate.');
  process.exit(1);
}

npx([
  'remotion', 'still', 'src/index.ts', 'DemoMaster', POSTER,
  `--frame=${POSTER_FRAME}`, `--scale=${1280 / 1920}`, '--image-format=png', '--log=error',
], ROOT);

mkdirSync(dirname(VIDEO_DEST), { recursive: true });
mkdirSync(dirname(POSTER_DEST), { recursive: true });
copyFileSync(WEB, VIDEO_DEST);
copyFileSync(POSTER, POSTER_DEST);
console.log(`Copied to frontend/public/videos/ (${Math.round(size / 1024)} KB) and frontend/public/images/landing/`);
