/**
 * Story 31.7: the stored crop format and its evaluation, against the shared
 * fixture that the Python mirror (Story 31.13) also reads.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  cropCentreAt,
  cropRectAt,
  fitFor,
  parseClipCrop,
  placementInOutput,
  type ClipCrop,
} from "@/lib/clipping/reframe/cropPath";
import type { ClipAspect } from "@/lib/clipping/outputSpec";

interface Fixture {
  cases: {
    name: string;
    crop: ClipCrop;
    evaluations: { t: number; centre: number; rect: { x: number; y: number; width: number; height: number } }[];
    placement?: { output: { width: number; height: number }; rect: Record<string, number> };
  }[];
  fit_cases: { source: { width: number; height: number }; aspect: ClipAspect; fit: string }[];
}

const fixture = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "shared", "fixtures", "clipping", "crop_path_cases.json"), "utf8"),
) as Fixture;

describe("crop path fixture", () => {
  it.each(fixture.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const crop = parseClipCrop(c.crop);
    expect(crop).not.toBeNull();
    for (const e of c.evaluations) {
      expect(cropCentreAt(crop!, e.t)).toBeCloseTo(e.centre, 9);
      expect(cropRectAt(crop!, e.t)).toEqual(e.rect);
    }
    if (c.placement) {
      expect(placementInOutput(crop!, c.placement.output.width, c.placement.output.height)).toEqual(
        c.placement.rect,
      );
    }
  });

  it("agrees on every fit case", () => {
    for (const f of fixture.fit_cases) {
      expect(fitFor(f.source.width, f.source.height, f.aspect), JSON.stringify(f)).toBe(f.fit);
    }
  });

  it("stores the fit each case declares", () => {
    for (const c of fixture.cases) {
      expect(fitFor(c.crop.source.width, c.crop.source.height, c.crop.aspect)).toBe(c.crop.fit);
    }
  });
});
