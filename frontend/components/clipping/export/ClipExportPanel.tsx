"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CircleCheck, CircleAlert, Download, RotateCcw, Upload, X } from "lucide-react";
import type { ClippingSupport } from "@/lib/clipping/capabilities";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { ClipQuality } from "@/lib/clipping/outputSpec";
import type { TranscriptSegment, TranscriptWord } from "@/lib/clipping/transcriptionApi";
import { clipExportApi, type ClipExportApi, type ClipExportFit } from "@/lib/clipping/export/exportApi";
import type { ClipCampaignApi } from "@/lib/clipping/campaignApi";
import { ClipCampaignAction } from "./ClipCampaignAction";
import {
  ClipExportRunError,
  PHASE_LABELS,
  runClipExport,
  type ExportPhase,
  type ExportWorker,
  type RunClipExportOptions,
} from "@/lib/clipping/export/runExport";
import {
  EXPORT_TARGETS,
  cloudExportAvailability,
  initialExportChoice,
  localQualities,
  readExportPreference,
  targetAvailability,
  writeExportPreference,
  type ExportTargetId,
} from "@/lib/clipping/export/target";

const PANEL = "border-[1.5px] border-ink bg-white p-4 sm:p-6";
const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";
const PRIMARY = `${BUTTON} bg-ink text-white hover:bg-ink/85`;
const SECONDARY = `${BUTTON} bg-white text-ink hover:bg-ink/5`;

export interface ClipExportPanelProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  file: File | null;
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  onClipChange: (clip: Clip) => void;
  /** From `ClippingCapabilityGate`; null when not known (Local at 1080p). */
  support?: ClippingSupport | null;
  api?: ClipExportApi;
  /** Clip to Campaign routes (Story 31.10); injected in tests. */
  campaignApi?: ClipCampaignApi;
  /** The shared media worker of the workspace. */
  loadWorker: () => Promise<ExportWorker>;
  /** Injected in tests. */
  upload?: RunClipExportOptions["upload"];
  createObjectUrl?: (blob: Blob) => string;
  revokeObjectUrl?: (url: string) => void;
}

type RunState =
  | { kind: "idle" }
  | { kind: "running"; phase: ExportPhase; percent: number }
  | { kind: "done"; slow: boolean }
  | { kind: "error"; message: string };

/** Status text shown at most every 10 percent or on a phase change. */
/** A safe download file name from the clip title. */
export function downloadName(title: string | null | undefined): string {
  const base = (title ?? "").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 80);
  return `${base || "clip"}.mp4`;
}

/** Supabase serves a public object as an attachment with this query parameter. */
export function publicDownloadUrl(url: string, name: string): string {
  try {
    const u = new URL(url);
    u.searchParams.set("download", name);
    return u.toString();
  } catch {
    return url;
  }
}

export function statusLine(phase: ExportPhase, percent: number): string {
  return `${PHASE_LABELS[phase]} ${Math.floor(percent / 10) * 10}%`;
}

export function ClipExportPanel({
  clientId,
  recordingId,
  clip,
  file,
  words,
  segments,
  onClipChange,
  support = null,
  api = clipExportApi,
  campaignApi,
  loadWorker,
  upload,
  createObjectUrl = (b) => URL.createObjectURL(b),
  revokeObjectUrl = (u) => URL.revokeObjectURL(u),
}: ClipExportPanelProps) {
  const headingId = useId();
  const groupName = useId();
  const cloud = cloudExportAvailability();
  const [choice, setChoice] = useState(() => initialExportChoice(support, readExportPreference(), cloud));
  // The capability decision can arrive after mount: take its default then (the remembered choice still wins).
  const supportKey = support ? `${support.status}:${support.status === "full" ? `${support.preferredExport}:${support.localQuality}` : support.reason}` : "none";
  const [seenSupport, setSeenSupport] = useState(supportKey);
  if (seenSupport !== supportKey) {
    setSeenSupport(supportKey);
    setChoice(initialExportChoice(support, readExportPreference(), cloud));
  }
  const [run, setRun] = useState<RunState>({ kind: "idle" });
  const [fits, setFits] = useState<ClipExportFit[]>([]);
  const [download, setDownload] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const downloadRef = useRef<string | null>(null);
  const revokeRef = useRef(revokeObjectUrl);
  const announced = useRef<string>("");

  const discarded = clip.status === "discarded";
  const running = run.kind === "running";
  const record = (clip.export ?? {}) as Record<string, unknown>;
  const exported = clip.export_state === "exported";
  const exportedUrl = typeof record.url === "string" ? record.url : null;

  // Fit list of an export made earlier (reload).
  useEffect(() => {
    if (!exported || fits.length) return;
    let active = true;
    api
      .get(clientId, recordingId, clip.id)
      .then((state) => {
        if (active) setFits(state.fits);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
    // Only when the clip or its export changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clientId, recordingId, clip.id, exported, record.id]);

  // Revoke the download URL when replaced or unmounted; stop a running export on unmount.
  useEffect(
    () => () => {
      abortRef.current?.abort();
      if (downloadRef.current) revokeRef.current(downloadRef.current);
    },
    [],
  );

  useEffect(() => {
    if (!running) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [running]);

  const setDownloadUrl = (url: string | null) => {
    if (downloadRef.current) revokeRef.current(downloadRef.current);
    downloadRef.current = url;
    setDownload(url);
  };

  const choose = (target: ExportTargetId, quality: ClipQuality) => {
    setChoice((c) => ({ ...c, target, quality }));
    writeExportPreference({ target, quality });
  };

  const start = async (quality: ClipQuality = choice.quality) => {
    if (!file || choice.target !== "local" || running || discarded) return;
    if (quality !== choice.quality) choose("local", quality);
    const controller = new AbortController();
    abortRef.current = controller;
    announced.current = "";
    setFits([]);
    setDownloadUrl(null);
    setRun({ kind: "running", phase: "preparing", percent: 0 });
    try {
      const worker = await loadWorker();
      const result = await runClipExport({
        clientId,
        recordingId,
        clip,
        file,
        quality,
        words,
        segments,
        worker,
        api,
        upload,
        signal: controller.signal,
        onProgress: (phase, fraction) => {
          const percent = Math.round(fraction * 100);
          const line = statusLine(phase, percent);
          if (line === announced.current) return;
          announced.current = line;
          setRun({ kind: "running", phase, percent });
        },
      });
      setDownloadUrl(createObjectUrl(result.render.blob));
      setFits(result.fits);
      onClipChange(result.clip);
      setRun({ kind: "done", slow: result.render.encoder === "software" || result.render.realtimeFactor < 1 });
    } catch (err) {
      if (err instanceof ClipExportRunError && err.cancelled) {
        setRun({ kind: "idle" });
      } else {
        setRun({ kind: "error", message: err instanceof ClipExportRunError ? err.message : "The export did not finish. Try again." });
      }
      api.get(clientId, recordingId, clip.id).then((s) => onClipChange(s.clip), () => undefined);
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
    }
  };

  const cancelStale = async () => {
    const id = typeof record.id === "string" ? record.id : null;
    if (!id) return;
    try {
      onClipChange(await api.cancel(clientId, recordingId, clip.id, id));
    } catch {
      setRun({ kind: "error", message: "The unfinished export could not be cancelled. Try again in a moment." });
    }
  };

  const qualities = localQualities(support);
  const canExport = !!file && choice.target === "local" && !discarded && !running;
  const failedMessage =
    run.kind === "error" ? run.message : clip.export_state === "failed" ? String(record.error_message ?? "The export did not finish.") : null;
  const orphanExport = clip.export_state === "exporting" && !running;
  const fileName = downloadName(clip.title);
  const downloadHref = download ?? (exported && exportedUrl ? publicDownloadUrl(exportedUrl, fileName) : null);

  return (
    <section aria-labelledby={headingId} className={PANEL + " space-y-4"}>
      <h3 id={headingId} className="font-display text-lg text-ink text-balance">
        Export clip
      </h3>

      {discarded && <p className="text-sm text-ink">This clip was discarded. Restore it to export it.</p>}

      <fieldset disabled={discarded || running} className="space-y-2">
        <legend className="text-sm font-medium text-ink">Where to create the video</legend>
        {EXPORT_TARGETS.map((t) => {
          const availability = targetAvailability(t.id, support, cloud);
          const id = `${groupName}-${t.id}`;
          return (
            <div key={t.id} className="flex min-h-11 items-start gap-3">
              <input
                id={id}
                type="radio"
                name={groupName}
                value={t.id}
                checked={choice.target === t.id}
                disabled={!availability.available}
                onChange={() => choose(t.id, t.id === "local" && !qualities.includes(choice.quality) ? qualities[0] : choice.quality)}
                aria-describedby={`${id}-desc`}
                className="mt-1 size-5 accent-ink"
              />
              <label htmlFor={id} className="text-sm text-ink">
                <span className="font-medium">{t.label}</span>
                <span id={`${id}-desc`} className="block text-ink/80">
                  {availability.available ? t.description : availability.reason}
                </span>
              </label>
            </div>
          );
        })}
      </fieldset>

      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor={`${groupName}-quality`} className="text-sm font-medium text-ink">
          Quality
        </label>
        <select
          id={`${groupName}-quality`}
          value={choice.quality}
          disabled={discarded || running}
          onChange={(e) => choose(choice.target ?? "local", e.target.value as ClipQuality)}
          className="min-h-11 border-[1.5px] border-ink bg-white px-3 text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
        >
          {qualities.map((q) => (
            <option key={q} value={q}>
              {q}
            </option>
          ))}
        </select>
      </div>

      {choice.note && <p className="text-sm text-ink/80 text-pretty">{choice.note}</p>}
      {!file && !discarded && <p className="text-sm text-ink/80">Select the recording file to export this clip.</p>}

      <div className="flex flex-wrap gap-3">
        {running ? (
          <button type="button" className={SECONDARY} onClick={() => abortRef.current?.abort()}>
            <X className="size-4" aria-hidden="true" />
            Cancel export
          </button>
        ) : (
          <button type="button" className={PRIMARY} disabled={!canExport} onClick={() => void start()}>
            <Upload className="size-4" aria-hidden="true" />
            {exported ? "Export again" : "Export"}
          </button>
        )}
        {downloadHref && !running && (
          <a
            href={downloadHref}
            download={fileName}
            target={download ? undefined : "_blank"}
            rel="noreferrer"
            className={SECONDARY}
          >
            <Download className="size-4" aria-hidden="true" />
            Download
          </a>
        )}
      </div>

      <p
        aria-live="polite"
        role="status"
        className="min-h-6 max-w-full truncate font-mono text-sm text-ink"
      >
        {run.kind === "running" ? statusLine(run.phase, run.percent) : run.kind === "done" ? "Export finished." : ""}
      </p>
      {running && <p className="text-sm text-ink">Keep this tab open until the export finishes.</p>}

      {run.kind === "done" && run.slow && choice.quality === "1080p" && qualities.includes("720p") && (
        <div className="space-y-2 text-sm text-ink">
          <p>This export was slower than the clip plays. A 720p export is faster on this computer.</p>
          <button type="button" className={SECONDARY} onClick={() => void start("720p")}>
            Export at 720p
          </button>
        </div>
      )}

      {orphanExport && (
        <div className="space-y-2 text-sm text-ink">
          <p>An export of this clip did not finish, or is running in another tab.</p>
          <button type="button" className={SECONDARY} onClick={() => void cancelStale()}>
            Cancel the unfinished export
          </button>
        </div>
      )}

      {exported && clip.export_stale && !running && (
        <div role="note" className="space-y-2 border-[1.5px] border-ink p-3 text-sm text-ink">
          <p>This clip changed after it was exported. Export it again to include the changes.</p>
          <button type="button" className={SECONDARY} disabled={!canExport} onClick={() => void start()}>
            <RotateCcw className="size-4" aria-hidden="true" />
            Re-export
          </button>
        </div>
      )}

      {failedMessage && !running && (
        <div role="alert" className="space-y-2 text-sm text-ink">
          <p className="flex items-start gap-2">
            <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>{failedMessage}</span>
          </p>
          <button type="button" className={SECONDARY} disabled={!canExport} onClick={() => void start()}>
            <RotateCcw className="size-4" aria-hidden="true" />
            Retry
          </button>
        </div>
      )}

      {exported && fits.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-sm font-medium text-ink">Where this video fits</h4>
          <ul className="space-y-2">
            {fits.map((f) => (
              <li key={`${f.platform}-${f.post_format}`} className="flex items-start gap-2 text-sm text-ink">
                {f.fits ? (
                  <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                ) : (
                  <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                )}
                <span>
                  <span className="font-medium">{f.label}</span>
                  {": "}
                  {f.fits ? "Fits." : f.messages.join(" ")}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {exported && !running && (
        <ClipCampaignAction
          clientId={clientId}
          recordingId={recordingId}
          clip={clip}
          onClipChange={onClipChange}
          api={campaignApi}
        />
      )}
    </section>
  );
}
