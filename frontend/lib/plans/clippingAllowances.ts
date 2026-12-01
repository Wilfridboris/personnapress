/**
 * Clipping allowances per plan, as listed on the pricing page and the plan
 * picker (Story 31.11). The frontend keeps its own copy of plan limits (the
 * plan feature lists are written out in the pages), so this mirrors the
 * backend's `CLIPPING_PLAN_LIMITS`; `shared/fixtures/plans/clipping_allowances.json`
 * holds the numbers and tests on both sides compare against it, so drift fails
 * a test. Kept outside the Clips area modules so marketing and account pages
 * may import it without loading any media code.
 * Placeholder numbers for the owner to confirm.
 */

export type ClippingTier = "trial" | "starter" | "growth" | "agency";

export interface ClippingAllowance {
  transcriptionMinutes: number;
  maxRecordingMinutes: number;
  suggestionRuns: number;
}

export const CLIPPING_ALLOWANCES: Record<ClippingTier, ClippingAllowance> = {
  trial: { transcriptionMinutes: 60, maxRecordingMinutes: 60, suggestionRuns: 3 },
  starter: { transcriptionMinutes: 300, maxRecordingMinutes: 120, suggestionRuns: 10 },
  growth: { transcriptionMinutes: 600, maxRecordingMinutes: 180, suggestionRuns: 20 },
  agency: { transcriptionMinutes: 2400, maxRecordingMinutes: 240, suggestionRuns: 80 },
};

function span(minutes: number): string {
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return `${hours} hour${hours === 1 ? "" : "s"}`;
  }
  return `${minutes} minutes`;
}

/** Feature lines for one plan card. */
export function clippingFeatureLines(tier: Exclude<ClippingTier, "trial">): string[] {
  const a = CLIPPING_ALLOWANCES[tier];
  return [
    `${span(a.transcriptionMinutes)} of video transcription per month`,
    `Video recordings up to ${span(a.maxRecordingMinutes)} long`,
    `${a.suggestionRuns} AI clip suggestion runs per month`,
  ];
}

/** One sentence about what the free trial includes for clipping. */
export function trialClippingLine(): string {
  const a = CLIPPING_ALLOWANCES.trial;
  return `The free trial includes ${span(a.transcriptionMinutes)} of video transcription (recordings up to ${span(a.maxRecordingMinutes)} long) and ${a.suggestionRuns} clip suggestion runs.`;
}
