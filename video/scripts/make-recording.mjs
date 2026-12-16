// Renders the fictional talk recording (and the pending Campaign's cover image, out/demo-cover.png) the clip review scene opens
// (src/recording/DemoRecording.tsx), adds a silent AAC track, and writes
// out/demo-recording.mp4 plus out/demo-recording.json (name, duration, size,
// frame rate). backend/scripts/seed_demo_video.py fingerprints that file, so
// run this before the seed, and re-run the seed whenever the file changes.
//
//   node scripts/make-recording.mjs      (from video/)
//
// Uses Remotion's bundled ffmpeg; nothing is downloaded.

import { mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { npx } from './lib/run.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'out');
const SILENT = join(OUT, 'demo-recording-video-only.mp4');
const FILE = join(OUT, 'demo-recording.mp4');

// The single source of the recording's format, script and timing (the seed reads it too).
const RECORDING = JSON.parse(readFileSync(join(ROOT, 'src', 'recording', 'talk.json'), 'utf8'));
const run = (args) => npx(args, ROOT);

mkdirSync(OUT, { recursive: true });
run(['remotion', 'render', 'src/index.ts', 'DemoRecording', SILENT, '--codec=h264', '--crf=23', '--muted', '--log=error']);
run([
  'remotion', 'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
  '-i', SILENT,
  '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000',
  '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '64k',
  '-t', String(RECORDING.seconds), '-movflags', '+faststart',
  FILE,
]);
rmSync(SILENT);
// The pending Campaign's featured image (Instagram posts need one).
run(['remotion', 'still', 'src/index.ts', 'DemoCover', join(OUT, 'demo-cover.png'), '--log=error']);

const meta = {
  file_name: RECORDING.fileName,
  duration_seconds: RECORDING.seconds,
  width: RECORDING.width,
  height: RECORDING.height,
  fps: RECORDING.fps,
  byte_size: statSync(FILE).size,
};
writeFileSync(join(OUT, 'demo-recording.json'), JSON.stringify(meta, null, 2) + '\n');
console.log(`Wrote out/demo-recording.mp4 (${Math.round(meta.byte_size / 1024)} KB), out/demo-recording.json and out/demo-cover.png`);
