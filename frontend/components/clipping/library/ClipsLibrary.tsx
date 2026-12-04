"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clapperboard, FileVideo, Trash2 } from "lucide-react";
import { APIError, clientsApi } from "@/lib/api";
import { recordingsApi as defaultRecordingsApi, type RecordingsApi, type SourceRecording } from "@/lib/clipping/recordingsApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import type { OpenRecordingResult } from "@/lib/clipping/openRecording";
import {
  clipCountsLine,
  formatCreatedDate,
  formatRecordingDuration,
  recordingStatusText,
} from "@/lib/clipping/library";
import { clearSessionFile, setSessionFile } from "@/lib/clipping/sessionFiles";
import { clipsRecordingHref } from "@/lib/routes";
import { subscribeNavigation, takeNavigationFocus } from "@/lib/navigation-focus";
import { ClippingCapabilityGate, type DetectClippingSupport } from "../ClippingCapabilityGate";
import { ClippingUsage } from "../ClippingUsage";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { OpenRecording, type CreateMediaRunner } from "../OpenRecording";

export const recordingsQueryKey = (clientId: string) => ["clip-recordings", clientId] as const;

const BUTTON =
  "inline-flex min-h-11 items-center justify-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";
const TONE: Record<string, string> = {
  neutral: "border-ink text-ink",
  working: "border-ink bg-highlighter text-ink",
  done: "border-ink bg-ink text-white",
  problem: "border-danger text-danger",
};

export interface ClipsLibraryProps {
  clientId: string;
  /** Reads the Client's name for the heading (tests inject a fake). */
  loadClient?: (clientId: string) => Promise<{ name: string }>;
  api?: RecordingsApi;
  usageApi?: ClippingUsageApi;
  detect?: DetectClippingSupport;
  createRunner?: CreateMediaRunner;
  fingerprint?: (file: Blob) => Promise<string>;
  /**
   * Arrived from Create (`?open=1`): focus the open-recording control once it
   * shows, then drop the parameter from the address. Focus only: the file
   * picker opens on the user's own action.
   */
  focusOpenRecording?: boolean;
}

/** A field the user types into: focus there means they started something. */
function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement ||
    target.isContentEditable
  );
}

/** How long to wait for the capability gate to show the control. */
const OPEN_FOCUS_WAIT_MS = 5000;

/**
 * The file input of the open-recording area when it can be used, else its
 * first enabled control (no allowance left, browser not supported), or null.
 */
function findOpenRecordingControl(area: HTMLElement): HTMLElement | null {
  const fileInput = area.querySelector<HTMLInputElement>('input[type="file"]:not([disabled])');
  if (fileInput) return fileInput;
  return (
    Array.from(
      area.querySelectorAll<HTMLElement>("a[href], button, input, select, textarea, [tabindex]")
    ).find(
      (el) =>
        el !== area &&
        el.tabIndex >= 0 &&
        !(el as HTMLButtonElement).disabled &&
        el.getAttribute("aria-disabled") !== "true"
    ) ?? null
  );
}

/**
 * The Clips library of a Client (Story 31.12): open a new recording, see each
 * recording with its status and clip counts, open or delete it, and the plan
 * usage. The list is readable on any device; opening a file needs the
 * desktop editor (the capability gate shows the message elsewhere, D-5).
 */
export function ClipsLibrary({
  clientId,
  loadClient = clientsApi.get,
  api = defaultRecordingsApi,
  usageApi,
  detect,
  createRunner,
  fingerprint,
  focusOpenRecording = false,
}: ClipsLibraryProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const listHeadingId = useId();
  const [usageKey, setUsageKey] = useState(0);
  const [announcement, setAnnouncement] = useState("");
  const listHeadingRef = useRef<HTMLHeadingElement>(null);
  const openRecordingRef = useRef<HTMLDivElement | null>(null);
  // The same element as state, so the ?open=1 effect runs once it is mounted.
  const [openRecordingArea, setOpenRecordingArea] = useState<HTMLDivElement | null>(null);
  const attachOpenRecordingArea = useCallback((el: HTMLDivElement | null) => {
    openRecordingRef.current = el;
    setOpenRecordingArea(el);
  }, []);
  const clientQuery = useQuery({
    queryKey: ["client", clientId],
    queryFn: () => loadClient(clientId),
    staleTime: 5 * 60_000,
  });
  const clientName = clientQuery.data?.name ?? null;
  const query = useQuery({
    queryKey: recordingsQueryKey(clientId),
    queryFn: () => api.list(clientId),
    staleTime: 15_000,
  });

  const onOpened = (result: OpenRecordingResult, file: File) => {
    setSessionFile(result.recording.id, file);
    setUsageKey((n) => n + 1);
    void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
    const href = clipsRecordingHref(clientId, result.recording.id);
    if (href) router.push(href);
  };

  const recordings = query.data?.items ?? [];

  // "Open a recording" in the empty state opens the file picker of the
  // open-recording control above (the action is the user's own click). When
  // the picker is not available (no allowance left, browser not supported),
  // focus goes to the first enabled control there, or to the area itself.
  const openRecordingFromEmptyState = () => {
    const area = openRecordingRef.current;
    if (!area) return;
    area.scrollIntoView?.({ block: "nearest" });
    const control = findOpenRecordingControl(area);
    (control ?? area).focus();
    if (control instanceof HTMLInputElement && control.type === "file") control.click();
  };

  // From Create: focus the control (never click it), waiting for the
  // capability gate to render it, then drop `?open=1` so a reload or Back
  // does not move focus again. The parameter is dropped on every path: found,
  // timed out, or the user did something else first (then focus stays theirs).
  const libraryHref = `/clients/${encodeURIComponent(clientId)}/clips`;
  const routerRef = useRef(router);
  useEffect(() => {
    routerRef.current = router;
  });
  // Set once this request is handled; cleared when the parameter is gone, so
  // choosing the card again on this page focuses the control again.
  const handledOpenRequest = useRef(false);

  // The arrival's navigation focus belongs to the control, not the H1: take
  // AppShell's mark for this page before PageHeader can (this layout effect
  // subscribes before PageHeader's passive effect does), while ?open=1 is set.
  useLayoutEffect(() => {
    if (!focusOpenRecording) return;
    const takeMark = () => {
      takeNavigationFocus(window.location.pathname);
    };
    takeMark();
    return subscribeNavigation(takeMark);
  }, [focusOpenRecording]);

  useEffect(() => {
    if (!focusOpenRecording) {
      handledOpenRequest.current = false;
      return;
    }
    const area = openRecordingArea;
    if (handledOpenRequest.current || !area) return;
    let done = false;
    const finish = (target: HTMLElement | null) => {
      if (done) return;
      done = true;
      handledOpenRequest.current = true;
      stopWatching();
      if (target) {
        target.scrollIntoView?.({ block: "nearest" });
        target.focus();
      }
      routerRef.current.replace(libraryHref, { scroll: false });
    };
    const tryFocus = () => {
      const control = findOpenRecordingControl(area);
      if (control) finish(control);
    };
    // The user acted before the control showed: leave focus where they put it.
    const onUserAction = (event: Event) => {
      if (event.target instanceof Node && area.contains(event.target)) return;
      finish(null);
    };
    const onFocusIn = (event: FocusEvent) => {
      if (isEditable(event.target)) onUserAction(event);
    };
    const observer = new MutationObserver(tryFocus);
    const timer = window.setTimeout(() => finish(area), OPEN_FOCUS_WAIT_MS);
    function stopWatching() {
      observer.disconnect();
      window.clearTimeout(timer);
      document.removeEventListener("keydown", onUserAction, true);
      document.removeEventListener("pointerdown", onUserAction, true);
      document.removeEventListener("focusin", onFocusIn, true);
    }
    observer.observe(area, { childList: true, subtree: true, attributes: true });
    document.addEventListener("keydown", onUserAction, true);
    document.addEventListener("pointerdown", onUserAction, true);
    document.addEventListener("focusin", onFocusIn, true);
    tryFocus();
    return () => {
      done = true;
      stopWatching();
    };
  }, [focusOpenRecording, openRecordingArea, libraryHref]);

  return (
    <div className="min-w-0 space-y-10">
      <div className="min-w-0">
        <PageHeader title="Clips" subtitle={clientName || "Client"} className="mb-4" />
        <p className="max-w-2xl text-sm text-graphite text-pretty">
          Turn a long recording into short vertical clips. The video stays on your computer; only its sound is
          sent for transcription.
        </p>
      </div>

      <div className="grid min-w-0 gap-8 lg:grid-cols-[minmax(0,1fr)_24rem]">
        <div
          ref={attachOpenRecordingArea}
          tabIndex={-1}
          className="min-w-0 focus:outline-2 focus:outline-offset-2 focus:outline-ink"
        >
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
        <div className="min-w-0">
          <ClippingUsage api={usageApi} refreshKey={usageKey} />
        </div>
      </div>

      <section aria-labelledby={listHeadingId} className="min-w-0">
        <h2
          id={listHeadingId}
          ref={listHeadingRef}
          tabIndex={-1}
          className="text-xl font-semibold tracking-tight text-ink focus-visible:outline-none"
        >
          Recordings
        </h2>
        <p role="status" aria-live="polite" className="sr-only">
          {announcement}
        </p>
        <div className="mt-4">
          {query.isPending ? (
            <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
              Loading recordings.
            </p>
          ) : query.isError && !query.data ? (
            <div role="alert" className="border-[1.5px] border-ink bg-white p-4">
              <p className="text-sm text-ink">The recordings could not be loaded. Check your connection and try again.</p>
              <button type="button" className={`${BUTTON} mt-3 bg-white hover:bg-highlighter`} onClick={() => void query.refetch()}>
                Try again
              </button>
            </div>
          ) : recordings.length === 0 ? (
            <EmptyState
              icon={Clapperboard}
              title="No recordings yet."
              body="Open a long video to find clips in it."
              headingLevel={3}
              action={{ type: "button", onClick: openRecordingFromEmptyState, children: "Open a recording" }}
            />
          ) : (
            <>
            {query.isError && (
              <p role="status" className="mb-4 border-[1.5px] border-ink bg-highlighter px-3 py-2 text-sm text-ink">
                The list could not be refreshed. It may be out of date.
              </p>
            )}
            <ul className="grid min-w-0 gap-4" aria-busy={query.isFetching || undefined}>
              {recordings.map((recording) => (
                <RecordingRow
                  key={recording.id}
                  clientId={clientId}
                  recording={recording}
                  api={api}
                  onDeleted={() => {
                    // The focused row is gone: keep keyboard users in the list and say what happened.
                    setAnnouncement(`${recording.file_name} deleted.`);
                    listHeadingRef.current?.focus();
                    clearSessionFile(recording.id);
                    queryClient.setQueryData<{ items: SourceRecording[] }>(recordingsQueryKey(clientId), (old) =>
                      old ? { items: old.items.filter((r) => r.id !== recording.id) } : old,
                    );
                    void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
                  }}
                />
              ))}
            </ul>
            </>
          )}
        </div>
      </section>
    </div>
  );
}

function RecordingRow({
  clientId,
  recording,
  api,
  onDeleted,
}: {
  clientId: string;
  recording: SourceRecording;
  api: RecordingsApi;
  onDeleted: () => void;
}) {
  const titleId = useId();
  const confirmId = useId();
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const deleteButtonRef = useRef<HTMLButtonElement>(null);
  const keepButtonRef = useRef<HTMLButtonElement>(null);
  const status = recordingStatusText(recording);
  const href = clipsRecordingHref(clientId, recording.id);
  const created = formatCreatedDate(recording.created_at);

  const startConfirm = () => {
    setError(null);
    setConfirming(true);
    // Focus the safe choice first.
    requestAnimationFrame(() => keepButtonRef.current?.focus());
  };
  const cancel = () => {
    setConfirming(false);
    requestAnimationFrame(() => deleteButtonRef.current?.focus());
  };
  const confirmDelete = async () => {
    setDeleting(true);
    setError(null);
    try {
      await api.remove(clientId, recording.id);
      onDeleted();
    } catch (err) {
      if (err instanceof APIError && err.status === 404) {
        // Already deleted elsewhere: the outcome the user asked for.
        onDeleted();
        return;
      }
      setError("The recording could not be deleted. Try again.");
      setDeleting(false);
    }
  };

  return (
    <li
      aria-labelledby={titleId}
      className="min-w-0 border-[1.5px] border-ink bg-white p-4 shadow-[4px_4px_0px_#111111] sm:p-5"
    >
      <div className="flex min-w-0 flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-start gap-3">
            <FileVideo className="mt-0.5 size-5 shrink-0 text-ink" aria-hidden="true" />
            <h3 id={titleId} className="min-w-0 break-words text-base font-semibold text-ink [overflow-wrap:anywhere]">
              {href ? (
                <Link
                  href={href}
                  className="underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
                >
                  {recording.file_name}
                </Link>
              ) : (
                recording.file_name
              )}
            </h3>
          </div>
          <p className="mt-1 font-mono text-xs text-graphite">
            {formatRecordingDuration(recording.duration_seconds)}
            {created ? ` · Added ${created}` : ""}
          </p>
          <p className="mt-3 flex flex-wrap items-center gap-2 text-sm">
            <span className={`inline-flex items-center border-[1.5px] px-2 py-0.5 font-mono text-xs ${TONE[status.tone]}`}>
              {status.label}
            </span>
            <span className="text-graphite">{clipCountsLine(recording.clip_counts)}</span>
          </p>
          {status.detail && <p className="mt-2 text-sm text-graphite text-pretty">{status.detail}</p>}
        </div>
        {!confirming && (
          <div className="flex shrink-0 flex-wrap gap-2">
            {href && (
              <Link href={href} className={`${BUTTON} bg-ink text-white hover:bg-graphite`} aria-describedby={titleId}>
                Open
              </Link>
            )}
            <button
              ref={deleteButtonRef}
              type="button"
              className={`${BUTTON} bg-white hover:bg-highlighter`}
              onClick={startConfirm}
              aria-describedby={titleId}
            >
              <Trash2 className="size-4" aria-hidden="true" />
              Delete
            </button>
          </div>
        )}
      </div>
      {confirming && (
        <div
          role="group"
          aria-labelledby={confirmId}
          className="mt-4 border-t-[1.5px] border-ink pt-4"
          onKeyDown={(e) => {
            if (e.key === "Escape" && !deleting) {
              e.stopPropagation();
              cancel();
            }
          }}
        >
          <p id={confirmId} className="text-sm text-ink text-pretty">
            Delete this recording? Its transcript, clips and exported files are deleted too. Campaigns made from its
            clips keep their video. This cannot be undone.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className={`${BUTTON} border-danger bg-danger text-white hover:opacity-85`}
              onClick={() => void confirmDelete()}
              disabled={deleting}
            >
              {deleting ? "Deleting" : "Delete recording"}
            </button>
            <button
              ref={keepButtonRef}
              type="button"
              className={`${BUTTON} bg-white hover:bg-highlighter`}
              onClick={cancel}
              disabled={deleting}
            >
              Keep it
            </button>
          </div>
          {error && (
            <p role="alert" className="mt-2 text-sm text-danger">
              {error}
            </p>
          )}
        </div>
      )}
    </li>
  );
}
