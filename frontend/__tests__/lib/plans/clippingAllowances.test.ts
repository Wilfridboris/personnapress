import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  CLIPPING_ALLOWANCES,
  clippingFeatureLines,
  trialClippingLine,
  type ClippingTier,
} from "@/lib/plans/clippingAllowances";

const FIXTURE = join(__dirname, "..", "..", "..", "..", "shared", "fixtures", "plans", "clipping_allowances.json");

describe("clipping allowances (Story 31.11)", () => {
  it("matches the shared fixture the backend also checks", () => {
    const fixture = JSON.parse(readFileSync(FIXTURE, "utf-8")) as Record<string, Record<string, number> | string>;
    const tiers = Object.keys(fixture).filter((k) => !k.startsWith("_")).sort();
    expect(Object.keys(CLIPPING_ALLOWANCES).sort()).toEqual(tiers);
    for (const tier of tiers as ClippingTier[]) {
      const row = fixture[tier] as Record<string, number>;
      expect(CLIPPING_ALLOWANCES[tier]).toEqual({
        transcriptionMinutes: row.transcription_minutes,
        maxRecordingMinutes: row.max_recording_minutes,
        suggestionRuns: row.suggestion_runs,
      });
    }
  });

  it("writes plain feature lines", () => {
    expect(clippingFeatureLines("growth")).toEqual([
      "10 hours of video transcription per month",
      "Video recordings up to 3 hours long",
      "20 AI clip suggestion runs per month",
    ]);
    expect(trialClippingLine()).toBe(
      "The free trial includes 1 hour of video transcription (recordings up to 1 hour long) and 3 clip suggestion runs.",
    );
    const all = [trialClippingLine(), ...clippingFeatureLines("starter"), ...clippingFeatureLines("agency")].join(" ");
    expect(all).not.toMatch(/[—]|--|!/);
  });
});
