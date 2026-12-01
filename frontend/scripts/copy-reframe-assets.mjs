// Copies the MediaPipe Tasks Vision WASM loaders and binaries from node_modules into public/, so the face detector used by clip
// reframe (Epic 31, Story 31.7) is served from the app's own origin (CA-6).
// Runs before `next dev` and `next build`; the output folder is gitignored.
// The BlazeFace model file is committed under public/vendor/mediapipe/models.
import { copyFileSync, existsSync, mkdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pkgDir = join(root, "node_modules", "@mediapipe", "tasks-vision");
if (!existsSync(join(pkgDir, "package.json"))) {
  console.error("reframe assets: @mediapipe/tasks-vision is not installed; run npm install first.");
  process.exit(1);
}
const { version } = JSON.parse(readFileSync(join(pkgDir, "package.json"), "utf8"));
const outDir = join(root, "public", "vendor", "mediapipe", `tasks-vision-${version}`);
// Both loader variants: classic workers (how Turbopack emits the media worker)
// load the classic one with importScripts, true module workers the module one.
const files = [
  "vision_wasm_internal.js",
  "vision_wasm_internal.wasm",
  "vision_wasm_module_internal.js",
  "vision_wasm_module_internal.wasm",
];

mkdirSync(outDir, { recursive: true });
for (const name of files) {
  const from = join(pkgDir, "wasm", name);
  if (!existsSync(from)) {
    console.error(`reframe assets: ${name} is missing from @mediapipe/tasks-vision.`);
    process.exit(1);
  }
  const to = join(outDir, name);
  if (existsSync(to) && statSync(to).size === statSync(from).size) continue;
  copyFileSync(from, to);
}
console.log(`reframe assets ready in public/vendor/mediapipe/tasks-vision-${version}`);
