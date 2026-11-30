"use client";

import { useEffect, useId, useRef, useState } from "react";
import { FileVideo, X } from "lucide-react";
import { ClippingError } from "@/lib/clipping/engine";
import {
  openErrorMessage,
  openRecording,
  type MediaRunner,
  type OpenRecordingResult,
  type OpenStage,
} from "@/lib/clipping/openRecording";
import { recordingsApi, type RecordingsApi } from "@/lib/clipping/recordingsApi";
import type { PutBlob } from "@/lib/clipping/audioUpload";

/** Creates the media worker client; the default loads it lazily (Story 31.1 rule). */
export type CreateMediaRunner = () => Promise<MediaRunner & { terminate?: () => void }>;

const createDefaultRunner: CreateMediaRunner = async () => {
  const { createMediaWorkerClient } = await import("@/lib/clipping/client");
  return createMediaWorkerClient();
};

interface OpenRecordingProps {
  clientId: string;
  /** Called once the recording's audio is ready (new, resumed, or reopened). */
  onOpened?: (result: OpenRecordingResult, file: File) => void;
  api?: RecordingsApi;
  createRunner?: CreateMediaRunner;
  fingerprint?: (file: Blob) => Promise<string>;
  put?: PutBlob;
}

type ViewState =
  | { phase: "idle" }
  | { phase: "busy"; stage: OpenStage; fileName: string }
  | { phase: "done"; result: OpenRecordingResult; fileName: string }
  | { phase: "error"; message: string; fileName: string | null }
  | { phase: "cancelled" };

const ACCEPT = "video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.webm,.mkv,.m4v";

function percent(fraction: number): number {
  return Math.max(0, Math.min(100, Math.round(fraction * 100)));
}

/** One short, bounded line for the live status (never a spinner). */
export function stageLine(stage: OpenStage): string {
  switch (stage.stage) {
    case "fingerprinting":
      return "Reading the file.";
    case "probing":
      return "Checking the recording.";
    case "matching":
      return "Looking for this recording in your library.";
    case "extracting":
      return `Preparing the sound for transcription: ${percent(stage.fraction)} percent.`;
    case "uploading":
      return `Uploading the sound: ${percent(stage.fraction)} percent.`;
    case "done":
      return "The sound is ready for transcription.";
  }
}

function stageProgress(stage: OpenStage): number | null {
  return stage.stage === "extracting" || stage.stage === "uploading" ? percent(stage.fraction) : null;
}

/**
 * Open a local recording for a Client (Story 31.2). Mounted by the Clips area
 * (Story 31.12) inside the capability gate. Only the extracted sound is
 * uploaded; the video stays on the user's computer.
 */
export function OpenRecording({
  clientId,
  onOpened,
  api = recordingsApi,
  createRunner = createDefaultRunner,
  fingerprint,
  put,
}: OpenRecordingProps) {
  const headingId = useId();
  const inputId = useId();
  const [view, setView] = useState<ViewState>({ phase: "idle" });
  const controllerRef = useRef<AbortController | null>(null);
  const runnerRef = useRef<(MediaRunner & { terminate?: () => void }) | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(
    () => () => {
      controllerRef.current?.abort();
      runnerRef.current?.terminate?.();
      runnerRef.current = null;
    },
    [],
  );

  async function handleFile(file: File) {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setView({ phase: "busy", stage: { stage: "fingerprinting" }, fileName: file.name });
    try {
      if (!runnerRef.current) runnerRef.current = await createRunner();
      const result = await openRecording({
        file,
        clientId,
        worker: runnerRef.current,
        api,
        signal: controller.signal,
        fingerprint,
        put,
        onStage: (stage) => {
          if (!controller.signal.aborted) setView({ phase: "busy", stage, fileName: file.name });
        },
      });
      // Finished, even if Cancel was pressed at the very last moment.
      setView({ phase: "done", result, fileName: file.name });
      onOpened?.(result, file);
    } catch (error) {
      if (controllerRef.current !== controller) return;
      if (error instanceof ClippingError && error.code === "aborted") {
        setView({ phase: "cancelled" });
      } else {
        setView({ phase: "error", message: openErrorMessage(error), fileName: file.name });
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  const busy = view.phase === "busy";
  const statusText =
    view.phase === "busy"
      ? stageLine(view.stage)
      : view.phase === "done"
        ? view.result.reopened
          ? "This recording was opened before. Its sound is ready."
          : "The sound is ready for transcription."
        : view.phase === "cancelled"
          ? "Cancelled. Nothing more was uploaded."
          : view.phase === "error"
            ? "The recording could not be opened."
            : "No recording selected.";
  const progress = view.phase === "busy" ? stageProgress(view.stage) : null;

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 sm:p-8 shadow-[4px_4px_0px_#111111]"
    >
      <div className="flex items-start gap-4">
        <FileVideo className="size-6 shrink-0 text-ink mt-0.5" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="text-xl font-semibold tracking-tight text-ink text-balance">
            Open a recording
          </h2>
          <p className="mt-3 text-sm text-graphite text-pretty">
            Choose a video file from your computer. Only its sound is uploaded, for transcription. The
            video stays on your computer.
          </p>

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <input
              ref={inputRef}
              id={inputId}
              type="file"
              accept={ACCEPT}
              className="sr-only"
              disabled={busy}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void handleFile(file);
              }}
            />
            <label
              htmlFor={inputId}
              aria-disabled={busy}
              className={
                "inline-flex min-h-11 cursor-pointer items-center gap-2 border-[1.5px] border-ink bg-ink px-4 text-sm font-medium text-paper transition-colors hover:bg-paper hover:text-ink has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ink has-[:focus-visible]:ring-offset-2" +
                (busy ? " pointer-events-none opacity-50" : "")
              }
            >
              <FileVideo className="size-4" aria-hidden="true" />
              {view.phase === "idle" ? "Choose a video file" : "Choose another file"}
            </label>
            {busy && (
              <button
                type="button"
                onClick={() => controllerRef.current?.abort()}
                className="inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-paper px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                <X className="size-4" aria-hidden="true" />
                Cancel
              </button>
            )}
          </div>

          {(view.phase === "busy" || view.phase === "done" || view.phase === "error") && (
            <p className="mt-4 truncate text-sm text-ink" title={view.fileName ?? undefined}>
              <span className="font-medium">File: </span>
              {view.fileName}
            </p>
          )}

          <p
            role="status"
            aria-live="polite"
            className="mt-3 max-w-full truncate font-mono text-sm text-graphite"
          >
            {statusText}
          </p>

          {progress !== null && (
            <div
              role="progressbar"
              aria-label={view.phase === "busy" ? stageLine(view.stage) : undefined}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progress}
              className="mt-2 h-2 w-full border-[1.5px] border-ink bg-paper"
            >
              <div
                className="h-full bg-ink motion-safe:transition-[width] motion-safe:duration-300"
                style={{ width: `${progress}%` }}
              />
            </div>
          )}

          {view.phase === "busy" && (
            <p className="mt-3 text-sm text-graphite">Keep this tab open until the sound is uploaded.</p>
          )}

          {view.phase === "done" && view.result.notice && (
            <p className="mt-3 text-sm text-ink text-pretty">{view.result.notice}</p>
          )}

          {view.phase === "error" && (
            <p role="alert" className="mt-3 text-sm text-ink text-pretty">
              {view.message}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
