"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { ArrowRight, FileVideo, X } from "lucide-react";
import { ClippingError } from "@/lib/clipping/engine";
import {
  openErrorMessage,
  openRecording,
  type MediaRunner,
  type OpenRecordingResult,
  type OpenStage,
} from "@/lib/clipping/openRecording";
import { recordingsApi, type RecordingsApi } from "@/lib/clipping/recordingsApi";
import { Button } from "@/components/ui/Button";
import { fileHandleStore, type FileHandleStore } from "@/lib/clipping/fileHandles";
import type { PutBlob } from "@/lib/clipping/audioUpload";
import {
  CHOOSE_PLAN_HREF,
  clippingUsageApi,
  formatMinutes,
  formatResetDate,
  type ClippingUsage,
  type ClippingUsageApi,
} from "@/lib/clipping/usageApi";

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
  /** Story 31.11: reads the remaining allowance shown before a file is chosen. */
  usageApi?: ClippingUsageApi;
  /**
   * s41: where the browser can remember files, the picker keeps the file's
   * handle (never its bytes) per recording, so the recording page can reopen it
   * after a reload. Tests inject a fake.
   */
  handleStore?: FileHandleStore;
}

/** One line about the plan before a long recording is chosen (Story 31.11). */
export function allowanceLine(usage: ClippingUsage): string {
  if (usage.plan === "lapsed") {
    return "Your subscription is not active, so new recordings cannot be transcribed until you choose a plan.";
  }
  if (usage.plan === "unverified") {
    return "We could not check your plan just now. You can still prepare a recording and transcribe it in a few minutes.";
  }
  const longest = `Recordings can be up to ${formatMinutes(usage.max_recording_seconds)} long on your plan.`;
  const left = usage.transcription.remaining_seconds;
  if (left === null) return longest;
  return `${formatMinutes(left)} of transcription left this month, until ${formatResetDate(usage.resets_on)}. ${longest}`;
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
  usageApi = clippingUsageApi,
  handleStore = fileHandleStore,
}: OpenRecordingProps) {
  const headingId = useId();
  const inputId = useId();
  const [view, setView] = useState<ViewState>({ phase: "idle" });
  const controllerRef = useRef<AbortController | null>(null);
  const runnerRef = useRef<(MediaRunner & { terminate?: () => void }) | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  /** The handle picker said "unsupported" after an await: the next click uses the plain input. */
  const [plainInput, setPlainInput] = useState(false);
  const [pickNote, setPickNote] = useState<string | null>(null);
  const [usage, setUsage] = useState<ClippingUsage | null>(null);
  /** Bumped after each opened recording so the allowance line is read again. */
  const [usageTick, setUsageTick] = useState(0);

  useEffect(() => {
    let live = true;
    // A missing allowance line never blocks opening a recording.
    usageApi
      .usage()
      .then((next) => {
        if (live) setUsage(next);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [usageApi, usageTick]);

  const outOfTime =
    !!usage &&
    (usage.plan === "lapsed" || (usage.transcription.remaining_seconds !== null && usage.transcription.remaining_seconds <= 0));

  useEffect(
    () => () => {
      controllerRef.current?.abort();
      runnerRef.current?.terminate?.();
      runnerRef.current = null;
    },
    [],
  );

  /** Where the browser remembers files, pick through the handle picker instead of the plain input. */
  async function pickWithHandle() {
    setPickNote(null);
    let picked: Awaited<ReturnType<FileHandleStore["pick"]>>;
    try {
      picked = await handleStore.pick();
    } catch {
      picked = { status: "unsupported" };
    }
    if (picked.status === "picked") void handleFile(picked.file, picked.handle);
    else if (picked.status === "unsupported") {
      // After an await the click no longer counts as the user's: never open the input from here.
      setPlainInput(true);
      setPickNote("Choose the file again.");
    }
  }

  async function handleFile(file: File, handle?: FileSystemFileHandle) {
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
      setUsageTick((n) => n + 1);
      // Only the handle is kept, never the bytes; a failure only means no Reopen later.
      if (handle) void handleStore.remember(result.recording.id, handle).catch(() => undefined);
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
    pickNote && !busy
      ? pickNote
      : view.phase === "busy"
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
          {usage && (
            <p className="mt-2 text-sm text-graphite text-pretty" data-testid="clipping-allowance">
              {allowanceLine(usage)}
              {outOfTime && (
                <>
                  {" "}
                  <Link
                    href={CHOOSE_PLAN_HREF}
                    className="inline-flex min-h-11 items-center font-medium text-ink underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
                  >
                    See plans
                  </Link>
                </>
              )}
            </p>
          )}

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <input
              ref={inputRef}
              id={inputId}
              type="file"
              accept={ACCEPT}
              className="sr-only"
              // Stays focusable while busy; the reason below says when another file can be chosen.
              aria-disabled={busy || undefined}
              aria-describedby={busy ? `${inputId}-reason` : undefined}
              onClick={(event) => {
                if (busy) {
                  event.preventDefault();
                  return;
                }
                setPickNote(null);
                if (plainInput || !handleStore.canRemember()) return;
                event.preventDefault();
                void pickWithHandle();
              }}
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
              <Button variant="secondary" iconStart={X} onClick={() => controllerRef.current?.abort()}>
                Cancel
              </Button>
            )}
          </div>
          {busy && (
            <p id={`${inputId}-reason`} className="mt-1 text-xs text-graphite">
              Another file can be chosen once this one is ready or cancelled.
            </p>
          )}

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

          {view.phase === "done" && view.result.usageNotice && (
            <div className="mt-3" role="status" aria-live="polite">
              <p className="text-sm text-ink text-pretty">{view.result.usageNotice}</p>
              <Button href={CHOOSE_PLAN_HREF} variant="secondary" iconEnd={ArrowRight} className="mt-3">
                See plans
              </Button>
            </div>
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
