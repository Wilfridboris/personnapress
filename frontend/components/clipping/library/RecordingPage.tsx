"use client";

import { useEffect, useId, useRef } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { APIError } from "@/lib/api";
import { recordingsApi as defaultRecordingsApi, type RecordingsApi } from "@/lib/clipping/recordingsApi";
import type { TranscriptionApi } from "@/lib/clipping/transcriptionApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import type { OpenRecordingResult } from "@/lib/clipping/openRecording";
import {
  formatCreatedDate,
  formatRecordingDuration,
  recordingStage,
  recordingStatusText,
  type RecordingStage,
} from "@/lib/clipping/library";
import { setSessionFile, useSessionFile } from "@/lib/clipping/sessionFiles";
import { clipsLibraryHref, clipsRecordingHref } from "@/lib/routes";
import { PageHeader } from "@/components/ui/PageHeader";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { ClippingCapabilityGate, type DetectClippingSupport } from "../ClippingCapabilityGate";
import { ClipStudioWorkspace, type ClipStudioWorkspaceProps } from "../ClipStudioWorkspace";
import { OpenRecording, type CreateMediaRunner } from "../OpenRecording";
import { TranscriptionStatus } from "../TranscriptionStatus";
import { TranscriptView } from "../TranscriptView";
import { recordingsQueryKey } from "./ClipsLibrary";

export const recordingQueryKey = (clientId: string, recordingId: string) =>
  ["clip-recording", clientId, recordingId] as const;

const STEPS: Array<{ stage: RecordingStage; label: string }> = [
  { stage: "audio", label: "Prepare the sound" },
  { stage: "transcribe", label: "Transcribe" },
  { stage: "clips", label: "Find and edit clips" },
];
const PANEL = "min-w-0 border-[1.5px] border-ink bg-white p-4 shadow-[4px_4px_0px_#111111] sm:p-6";

/** " · Added 3 Dec 2026" for the header line, or nothing when the date is unknown. */
function recordingCreatedLine(recording: { created_at: string }): string {
  const created = formatCreatedDate(recording.created_at);
  return created ? ` · Added ${created}` : "";
}

/** A 404, or a 422 for an id that is not a UUID: the recording cannot exist. */
function isMissing(err: unknown): boolean {
  return err instanceof APIError && (err.status === 404 || err.status === 422);
}

export interface RecordingPageProps {
  clientId: string;
  recordingId: string;
  api?: RecordingsApi;
  transcriptionApi?: TranscriptionApi;
  usageApi?: ClippingUsageApi;
  detect?: DetectClippingSupport;
  createRunner?: CreateMediaRunner;
  fingerprint?: (file: Blob) => Promise<string>;
  /** Poll interval of the transcription status. */
  transcriptionPollMs?: number;
  /** Retries of a failed recording read (a 404 is never retried). */
  retries?: number;
  /** Injected APIs and loaders for the studio workspace (tests). */
  workspaceProps?: Partial<Omit<ClipStudioWorkspaceProps, "clientId" | "recordingId" | "file" | "onFileSelected" | "support">>;
}

/**
 * One recording in the Clips area (Story 31.12). Drives the flow in order with
 * one next step at a time: prepare the sound (open the file, which also
 * resumes an unfinished upload), transcribe, then find and edit clips in the
 * studio. The file chosen in this tab is kept in memory only
 * (`sessionFiles`); after a reload the workspace asks for it again.
 */
export function RecordingPage({
  clientId,
  recordingId,
  api = defaultRecordingsApi,
  transcriptionApi,
  usageApi,
  detect,
  createRunner,
  fingerprint,
  transcriptionPollMs,
  retries = 2,
  workspaceProps,
}: RecordingPageProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const file = useSessionFile(recordingId);
  const stepHeadingRef = useRef<HTMLHeadingElement>(null);
  const stepHeadingId = useId();
  const query = useQuery({
    queryKey: recordingQueryKey(clientId, recordingId),
    queryFn: () => api.get(clientId, recordingId),
    retry: (count, err) => !isMissing(err) && count < retries,
  });
  const recording = query.data;
  const stage = recording ? recordingStage(recording.status) : null;

  // Move focus to the new step's heading when the step changes (not on first load).
  const lastStage = useRef<RecordingStage | null>(null);
  useEffect(() => {
    if (!stage) return;
    if (lastStage.current && lastStage.current !== stage) stepHeadingRef.current?.focus();
    lastStage.current = stage;
  }, [stage]);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: recordingQueryKey(clientId, recordingId) });
    void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
  };

  const onOpened = (result: OpenRecordingResult, opened: File) => {
    setSessionFile(result.recording.id, opened);
    if (result.recording.id !== recordingId) {
      // A different file was chosen: it is its own recording.
      void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
      const href = clipsRecordingHref(clientId, result.recording.id);
      if (href) router.push(href);
      return;
    }
    queryClient.setQueryData(recordingQueryKey(clientId, recordingId), result.recording);
    refresh();
  };

  // The H1 and the tab: the file name, or "Recording" when it is empty.
  const recordingTitle = recording?.file_name?.trim() || "Recording";
  // The route's metadata cannot read the API (server components must not), so name the tab here.
  useDocumentTitle(recording ? recordingTitle : null);

  const libraryHref = clipsLibraryHref(clientId);
  const back = libraryHref
    ? { href: libraryHref, label: "Back to Clips" }
    : { href: "/clients", label: "Back to Clients" };

  // One PageHeader, first child of the page in every state, so loading, error
  // and loaded keep the same H1 element and focus after navigation stays on it.
  const missing = !query.isPending && !recording && isMissing(query.error);
  const headerTitle = query.isPending
    ? "Recording"
    : !recording
      ? missing
        ? "This recording was not found"
        : "The recording could not be loaded"
      : recordingTitle;
  const header = (
    <PageHeader
      title={headerTitle}
      back={back}
      className="mb-0"
      meta={
        recording ? (
          <p className="font-mono text-xs">
            {formatRecordingDuration(recording.duration_seconds)}
            {recordingCreatedLine(recording)} · {recordingStatusText(recording).label}
          </p>
        ) : undefined
      }
    />
  );

  if (query.isPending) {
    return (
      <div className="min-w-0 space-y-6">
        {header}
        <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
          Loading the recording.
        </p>
      </div>
    );
  }

  // A failed background refresh keeps the page (and the editor) on screen; only a first load failure replaces it.
  if (!recording) {
    return (
      <div className="min-w-0 space-y-6">
        {header}
        <div role="alert" className={PANEL}>
          <p className="text-sm text-graphite text-pretty">
            {missing
              ? "It may have been deleted. Go back to the list of recordings."
              : "Check your connection and try again."}
          </p>
          {!missing && (
            <button
              type="button"
              onClick={() => void query.refetch()}
              className="mt-4 inline-flex min-h-11 items-center border-[1.5px] border-ink bg-white px-4 text-sm font-medium hover:bg-[#FFF1B8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
            >
              Try again
            </button>
          )}
        </div>
      </div>
    );
  }

  const status = recordingStatusText(recording);
  const currentIndex = STEPS.findIndex((s) => s.stage === stage);
  const stepTitle =
    stage === "audio" ? "Prepare the sound" : stage === "transcribe" ? "Transcribe the recording" : "Find and edit clips";

  return (
    <div className="min-w-0 space-y-8">
      {header}
      {query.isError && (
        <p role="status" className="border-[1.5px] border-ink bg-[#FFF1B8] px-3 py-2 text-sm text-ink">
          The latest status could not be loaded. What you see may be out of date.
        </p>
      )}

      <ol aria-label="Steps" className="flex min-w-0 flex-wrap gap-x-6 gap-y-2">
        {STEPS.map((step, i) => {
          const done = i < currentIndex;
          const current = i === currentIndex;
          return (
            <li
              key={step.stage}
              aria-current={current ? "step" : undefined}
              className={`flex items-center gap-2 text-sm ${current ? "font-semibold text-ink" : "text-graphite"}`}
            >
              <span
                aria-hidden="true"
                className={`inline-flex size-6 shrink-0 items-center justify-center border-[1.5px] border-ink font-mono text-xs ${
                  done ? "bg-ink text-white" : current ? "bg-[#FFF1B8] text-ink" : "bg-white text-ink"
                }`}
              >
                {done ? <Check className="size-3.5" /> : i + 1}
              </span>
              <span>
                {step.label}
                {done ? <span className="sr-only"> (done)</span> : null}
              </span>
            </li>
          );
        })}
      </ol>

      <section aria-labelledby={stepHeadingId} className="min-w-0">
        <h2
          id={stepHeadingId}
          ref={stepHeadingRef}
          tabIndex={-1}
          className="text-xl font-semibold tracking-tight text-ink focus-visible:outline-none"
        >
          {stepTitle}
        </h2>

        {stage === "audio" && (
          <div className="mt-4 space-y-4">
            <p className="max-w-2xl text-sm text-graphite text-pretty">
              {status.detail ?? "Open the file to prepare its sound."} Choose the same file,{" "}
              <span className="break-all font-medium text-ink">{recording.file_name}</span>. An unfinished upload
              resumes where it stopped.
            </p>
            <ClippingCapabilityGate detect={detect}>
              {() => (
                <OpenRecording
                  clientId={clientId}
                  onOpened={onOpened}
                  api={api}
                  usageApi={usageApi}
                  createRunner={createRunner}
                  fingerprint={fingerprint}
                />
              )}
            </ClippingCapabilityGate>
          </div>
        )}

        {stage === "transcribe" && (
          <div className="mt-4 space-y-4">
            <p className="max-w-2xl text-sm text-graphite text-pretty">
              The sound is ready. Transcription finds every word with its time, so clips can be suggested and
              trimmed on word boundaries.
            </p>
            <div className={PANEL}>
              <TranscriptionStatus
                clientId={clientId}
                recordingId={recordingId}
                api={transcriptionApi}
                pollMs={transcriptionPollMs}
                onTranscribed={refresh}
              />
            </div>
          </div>
        )}

        {stage === "clips" && (
          <div className="mt-4 min-w-0">
            <ClippingCapabilityGate
              detect={detect}
              renderUnsupported={() => (
                <div className="mt-6 min-w-0">
                  <TranscriptView clientId={clientId} recordingId={recordingId} api={transcriptionApi} />
                </div>
              )}
            >
              {(support) => (
                <ClipStudioWorkspace
                  {...workspaceProps}
                  clientId={clientId}
                  recordingId={recordingId}
                  file={file}
                  onFileSelected={(selected) => setSessionFile(recordingId, selected)}
                  support={support}
                  recordingApi={workspaceProps?.recordingApi ?? api}
                  transcriptApi={workspaceProps?.transcriptApi ?? transcriptionApi}
                />
              )}
            </ClippingCapabilityGate>
          </div>
        )}
      </section>
    </div>
  );
}
