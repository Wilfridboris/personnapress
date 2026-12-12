/**
 * Plain words for the Clips library and the recording page (Story 31.12).
 * Pure: the components and their tests share these.
 */

import { UNTITLED_CAMPAIGN } from "@/lib/campaignTitle";
import type { RecordingClipCounts, SourceRecording, SourceRecordingStatus } from "./recordingsApi";

export type RecordingStage = "audio" | "transcribe" | "clips";

/** Which step a recording is on: prepare the sound, transcribe it, or find and edit clips. */
export function recordingStage(status: SourceRecordingStatus | string): RecordingStage {
  switch (status) {
    case "audio_ready":
    case "transcribing":
    case "transcription_failed":
      return "transcribe";
    case "transcribed":
      return "clips";
    default:
      // created, audio_uploading, failed, audio_expired, or a status this build does not know.
      return "audio";
  }
}

/** The six steps of a recording page (s41): Prepare, Transcribe and find clips, Pick clips, Edit, Export, Post. */
export type StudioStep = 1 | 2 | 3 | 4 | 5 | 6;
/** The steps the clip workspace draws (3 to 6). */
export type WorkspaceStep = 3 | 4 | 5 | 6;

export interface StudioStepInfo {
  step: StudioStep;
  /** Short name in the stepper. */
  label: string;
  /** The heading of the step on the page. */
  title: string;
}

export const STUDIO_STEPS: readonly StudioStepInfo[] = [
  { step: 1, label: "Prepare", title: "Prepare the sound" },
  { step: 2, label: "Transcribe and find clips", title: "Transcribe and find clips" },
  { step: 3, label: "Pick clips", title: "Pick clips" },
  { step: 4, label: "Edit", title: "Edit the clip" },
  { step: 5, label: "Export", title: "Export the clip" },
  { step: 6, label: "Post", title: "Post the clip" },
];

export function studioStepInfo(step: StudioStep): StudioStepInfo {
  return STUDIO_STEPS[step - 1];
}

/** What the page knows about the clip suggestion run (from `ClipSuggestionStatus`). */
export interface StudioSuggestionState {
  running: boolean;
  /** A run was ever started for this recording. */
  hasRun: boolean;
  /** The latest run stopped with a failure. */
  failed: boolean;
}

export interface StudioStepInput {
  recordingStatus: SourceRecordingStatus | string;
  /** Null while the suggestion status is not known yet. */
  suggestion: StudioSuggestionState | null;
  /** Null while the clips are loading. */
  clipCount: number | null;
  /** A clip is selected in the workspace. */
  selected: boolean;
}

/**
 * The step a recording is on (s41): no sound yet is 1; sound ready,
 * transcribing, or clips not found yet (or being found) is 2; clips and none
 * selected is 3; a clip selected is 4. Steps 5 and 6 are only reached by
 * choosing them. Null while a transcribed recording's suggestion status or
 * clips are still loading, so the page never shows a step it then leaves.
 */
export function currentStudioStep({
  recordingStatus,
  suggestion,
  clipCount,
  selected,
}: StudioStepInput): StudioStep | null {
  const stage = recordingStage(recordingStatus);
  if (stage === "audio") return 1;
  if (stage === "transcribe") return 2;
  if (suggestion?.running) return 2;
  if (!suggestion || clipCount === null) return null;
  if (clipCount === 0 && (!suggestion.hasRun || suggestion.failed)) return 2;
  return selected ? 4 : 3;
}

/**
 * The step to show after the automatic step moved from `previous` to `next`
 * (s41): a step the user chose stays until the automatic step moves forward
 * past it, so picking a clip on Export, or a finished "Find clips again",
 * never pulls the user back.
 */
export function keepChosenStep(
  chosen: StudioStep | null,
  previous: StudioStep | null,
  next: StudioStep | null,
): StudioStep | null {
  if (chosen === null || next === null) return chosen;
  if (next > chosen && (previous === null || previous <= chosen)) return null;
  return chosen;
}

/** Reasons the server records on a failed recording (31.2 and 31.3), in plain words. */
const FAILURE_REASONS: Record<string, string> = {
  upload_timed_out: "Preparing the sound stopped before it finished. Open the file again to resume.",
  cancelled: "Preparing the sound was cancelled. Open the file again to resume.",
  provider_unavailable: "The transcription service was busy or unavailable. Try again in a few minutes.",
  provider_rejected: "The transcription service could not read this sound. Open the file again to prepare it.",
  not_configured: "Transcription was not available. Try again later.",
  audio_missing: "Part of the prepared sound is missing. Open the file again to prepare it.",
  audio_changed: "Part of the prepared sound changed after upload. Open the file again to prepare it.",
  storage_unavailable: "The prepared sound could not be read. Try again in a few minutes.",
  timed_out: "Transcription took too long and stopped. Try again; finished parts are kept.",
  interrupted: "Transcription stopped before it finished. Try again; finished parts are kept.",
  internal: "Transcription stopped because of an error on our side. Try again in a few minutes.",
};

export interface RecordingStatusText {
  /** Short status in plain words. */
  label: string;
  /** A sentence with the reason or the next step, when there is one. */
  detail: string | null;
  tone: "neutral" | "working" | "done" | "problem";
}

export function recordingStatusText(recording: Pick<SourceRecording, "status" | "failure_reason">): RecordingStatusText {
  const reason = recording.failure_reason ? FAILURE_REASONS[recording.failure_reason] ?? null : null;
  switch (recording.status) {
    case "created":
      return { label: "Audio not prepared yet", detail: "Open the file to prepare its sound.", tone: "neutral" };
    case "audio_uploading":
      return { label: "Audio being prepared", detail: "If this stopped, open the file again to resume.", tone: "working" };
    case "audio_ready":
      return { label: "Ready to transcribe", detail: null, tone: "neutral" };
    case "transcribing":
      return { label: "Transcribing", detail: null, tone: "working" };
    case "transcribed":
      return { label: "Transcribed", detail: null, tone: "done" };
    case "transcription_failed":
      return {
        label: "Transcription failed",
        detail: reason ?? "Transcription stopped. Try again.",
        tone: "problem",
      };
    case "audio_expired":
      return {
        label: "Audio deleted",
        detail: "The sound is kept for 72 hours before transcription. Open the file again to prepare it.",
        tone: "problem",
      };
    case "failed":
      return { label: "Failed", detail: reason ?? "Open the file again to prepare its sound.", tone: "problem" };
    default:
      return { label: "Unknown status", detail: null, tone: "neutral" };
  }
}

const EMPTY_COUNTS: RecordingClipCounts = { suggested: 0, accepted: 0, exported: 0, in_campaign: 0 };

/**
 * "4 clips (3 suggested, 1 accepted). 1 exported, 1 in a Campaign.", or "No clips yet".
 * Suggested and kept split the clips; exported and in a Campaign are facts
 * about some of those clips, so they are not added to the total.
 */
export function clipCountsLine(counts: RecordingClipCounts | null | undefined): string {
  const c = counts ?? EMPTY_COUNTS;
  const total = c.suggested + c.accepted;
  if (!total) return "No clips yet";
  const split: string[] = [];
  if (c.suggested) split.push(`${c.suggested} suggested`);
  if (c.accepted) split.push(`${c.accepted} kept`);
  const facts: string[] = [];
  if (c.exported) facts.push(`${c.exported} exported`);
  if (c.in_campaign) facts.push(`${c.in_campaign} in ${c.in_campaign === 1 ? "a Campaign" : "Campaigns"}`);
  const head = `${total} ${total === 1 ? "clip" : "clips"} (${split.join(", ")}).`;
  return facts.length ? `${head} ${facts.join(", ")}.` : head;
}

/** "1:05:09" or "4:09" for a recording length. */
export function formatRecordingDuration(seconds: number): string {
  const total = Math.max(0, Math.round(Number.isFinite(seconds) ? seconds : 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/** "1 December 2026" in the reader's time zone. */
export function formatCreatedDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

export interface RecordingCampaignLinks {
  /** The Campaigns to link to, as the server sent them (at most 3). */
  links: { id: string; title: string }[];
  /** How many more Campaigns use this recording's clips: "and 2 more". 0 when none. */
  more: number;
}

/**
 * The "In a Campaign: Spring launch" links of a library row (s28, kit 2.5),
 * plus how many Campaigns the list leaves out. Entries without an id are
 * dropped; an empty title reads "Untitled Campaign".
 */
export function recordingCampaignLinks(
  recording: Pick<SourceRecording, "campaigns" | "campaign_count">,
): RecordingCampaignLinks {
  const links = (recording.campaigns ?? [])
    .filter((c) => !!c && typeof c.id === "string" && c.id.length > 0)
    .map((c) => ({ id: c.id, title: c.title?.trim() || UNTITLED_CAMPAIGN }));
  const count = Number.isFinite(recording.campaign_count) ? Math.floor(recording.campaign_count as number) : 0;
  return { links, more: Math.max(0, count - links.length) };
}

/** "and 2 more" (or "and 1 more") after the listed Campaigns; empty when none are left out. */
export function moreCampaignsText(more: number): string {
  return more > 0 ? `and ${more} more` : "";
}
