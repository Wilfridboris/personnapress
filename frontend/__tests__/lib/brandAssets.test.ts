import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  BRAND_LOGO_IMAGE,
  BRAND_LOGO_IMAGE_SIZE,
  BRAND_OG_IMAGE,
  BRAND_OG_IMAGE_HEIGHT,
  BRAND_OG_IMAGE_WIDTH,
} from "@/lib/brand";

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

/** Width and height from a PNG's IHDR chunk (always the first chunk). */
function pngSize(publicPath: string): { width: number; height: number } {
  const bytes = readFileSync(resolve(__dirname, "../../public", `.${publicPath}`));
  expect(bytes.subarray(0, 8).equals(PNG_SIGNATURE)).toBe(true);
  expect(bytes.toString("ascii", 12, 16)).toBe("IHDR");
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
}

describe("committed brand images", () => {
  it("the OG image is a real PNG of the size the metadata declares", () => {
    expect(pngSize(BRAND_OG_IMAGE)).toEqual({ width: BRAND_OG_IMAGE_WIDTH, height: BRAND_OG_IMAGE_HEIGHT });
    expect([BRAND_OG_IMAGE_WIDTH, BRAND_OG_IMAGE_HEIGHT]).toEqual([1200, 630]);
  });

  it("the logo is a square PNG of the declared size", () => {
    const { width, height } = pngSize(BRAND_LOGO_IMAGE);
    expect(width).toBe(height);
    expect(width).toBe(BRAND_LOGO_IMAGE_SIZE);
  });
});
