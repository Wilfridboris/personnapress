// Writes every brand raster and the vector favicon from the PersonPress mark.
// Run from frontend/: `node scripts/generate-brand-assets.mjs`. The outputs are
// committed, so the server never renders them (and never needs local fonts).
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import sharp from "sharp";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");

// Keep in step with components/brand/BrandMark.tsx and app/globals.css.
const MARK_PATH = "M0 22A22 22 0 0 1 22 0H56V22A8 8 0 0 1 48 30H36A12 12 0 0 0 24 42V62H0Z";
const PAPER = "#F9F9F6";
const INK = "#111111";
const HIGHLIGHTER = "#FFF1B8";
const BRAND_NAME = "PersonPress";
const BRAND_TAGLINE = "Publish the expertise only you have.";

/** Rounds to 4 decimals so float noise (14.000000000000002) never reaches a file. */
const num = (n) => Number(n.toFixed(4));

/** The two mark pieces inside a 100x100 box, scaled and placed at (x, y). */
function mark({ x, y, size, first, second }) {
  return `<g transform="translate(${num(x)} ${num(y)}) scale(${num(size / 100)})">
    <path d="${MARK_PATH}" fill="${first}"/>
    <path d="${MARK_PATH}" fill="${second}" transform="rotate(180 50 50)"/>
  </g>`;
}

/** Square tile: Paper background, Ink mark, `pad` as a fraction of the side. */
function tileSvg(side, { pad, radius = 0 }) {
  const size = side * (1 - pad * 2);
  const offset = side * pad;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${side}" height="${side}" viewBox="0 0 ${side} ${side}">
  <rect width="${side}" height="${side}" rx="${num(radius)}" fill="${PAPER}"/>
  ${mark({ x: offset, y: offset, size, first: INK, second: INK })}
</svg>
`;
}

const OG_WIDTH = 1200;
const OG_HEIGHT = 630;
const OG_LEFT = 120;
/** The tagline may use any width up to the right margin, whatever font renders it. */
const OG_TAGLINE_MAX = OG_WIDTH - OG_LEFT * 2;
const TAGLINE_FONT = "'Playfair Display', Georgia, 'Times New Roman', serif";

const TAGLINE_SIZE = 56;

function taglineText(x, y, size = TAGLINE_SIZE) {
  return `<text x="${x}" y="${y}" fill="${PAPER}" font-family="${TAGLINE_FONT}"
        font-size="${num(size)}" font-weight="700">${BRAND_TAGLINE}</text>`;
}

/** Width the tagline renders at with the fonts on this machine. */
async function measuredTaglineWidth() {
  const probe = `<svg xmlns="http://www.w3.org/2000/svg" width="3000" height="120">${taglineText(0, 80)}</svg>`;
  const { info } = await sharp(Buffer.from(probe)).trim().toBuffer({ resolveWithObject: true });
  return info.width;
}

function ogSvg(taglineWidth) {
  const W = OG_WIDTH;
  const H = OG_HEIGHT;
  const markSize = 168;
  // A wider fallback font gets a smaller size so the line keeps inside the
  // margins (librsvg ignores textLength); a narrower one keeps the full size.
  const taglineSize = TAGLINE_SIZE * Math.min(1, OG_TAGLINE_MAX / taglineWidth);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">
  <rect width="${W}" height="${H}" fill="${INK}"/>
  ${mark({ x: OG_LEFT, y: 150, size: markSize, first: PAPER, second: HIGHLIGHTER })}
  <text x="324" y="262" fill="${PAPER}" font-family="Inter, 'Segoe UI', Helvetica, Arial, sans-serif"
        font-size="96" font-weight="600" letter-spacing="-2.4">${BRAND_NAME}</text>
  <rect x="${OG_LEFT}" y="390" width="72" height="4" fill="${HIGHLIGHTER}"/>
  ${taglineText(OG_LEFT, 472, taglineSize)}
</svg>
`;
}

/** PNG-in-ICO container, written by hand (each image is a whole PNG file). */
function ico(pngs) {
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(pngs.length, 4);
  const entries = [];
  let offset = 6 + 16 * pngs.length;
  for (const { size, data } of pngs) {
    const e = Buffer.alloc(16);
    e.writeUInt8(size >= 256 ? 0 : size, 0);
    e.writeUInt8(size >= 256 ? 0 : size, 1);
    e.writeUInt8(0, 2); // palette colours
    e.writeUInt8(0, 3); // reserved
    e.writeUInt16LE(1, 4); // planes
    e.writeUInt16LE(32, 6); // bits per pixel
    e.writeUInt32LE(data.length, 8);
    e.writeUInt32LE(offset, 12);
    offset += data.length;
    entries.push(e);
  }
  return Buffer.concat([header, ...entries, ...pngs.map((p) => p.data)]);
}

async function png(svg, size) {
  return sharp(Buffer.from(svg)).resize(size, size).png({ compressionLevel: 9 }).toBuffer();
}

async function write(relPath, data) {
  const file = join(ROOT, relPath);
  await mkdir(dirname(file), { recursive: true });
  await writeFile(file, data);
  console.log(`wrote ${relPath}`);
}

async function main() {
  // Browser-tab icon: a rounded Paper tile so the Ink mark reads on dark tab bars too.
  const tab = tileSvg(100, { pad: 0.14, radius: 18 });
  await write("app/icon.svg", tab);
  await write("app/icon.png", await png(tileSvg(96, { pad: 0.14, radius: 17 }), 96));
  await write(
    "app/favicon.ico",
    ico(
      await Promise.all(
        [16, 32, 48].map(async (size) => ({
          size,
          data: await png(tileSvg(size, { pad: 0.1, radius: size * 0.18 }), size),
        })),
      ),
    ),
  );

  // iOS masks the corners itself, so the tile stays square with room around the mark.
  await write("app/apple-icon.png", await png(tileSvg(180, { pad: 0.2 }), 180));

  // Manifest icons double as maskable: keep the mark inside the 80% safe circle.
  await write("public/web-app-manifest-192x192.png", await png(tileSvg(192, { pad: 0.24 }), 192));
  await write("public/web-app-manifest-512x512.png", await png(tileSvg(512, { pad: 0.24 }), 512));

  // Square logo for JSON-LD Organization.logo and the old logo URL's redirect.
  await write("public/images/personpress-logo.png", await png(tileSvg(512, { pad: 0.16 }), 512));

  const taglineWidth = await measuredTaglineWidth();
  console.log(`tagline renders ${taglineWidth}px wide (cap ${OG_TAGLINE_MAX}px)`);
  await write(
    "public/images/personpress-opengraph.png",
    await sharp(Buffer.from(ogSvg(taglineWidth))).png({ compressionLevel: 9 }).toBuffer(),
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
