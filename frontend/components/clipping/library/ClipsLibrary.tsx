"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clapperboard, Trash2 } from "lucide-react";
import { APIError, clientsApi } from "@/lib/api";
import { recordingsApi as defaultRecordingsApi, type RecordingsApi, type SourceRecording } from "@/lib/clipping/recordingsApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import type { OpenRecordingResult } from "@/lib/clipping/openRecording";
import {
  clipCountsLine,
  formatCreatedDate,
  formatRecordingDuration,
  moreCampaignsText,
  recordingCampaignLinks,
  recordingStatusText,
} from "@/lib/clipping/library";
import { recordingDisplayStatus } from "@/lib/status";
import { clearSessionFile, setSessionFile } from "@/lib/clipping/sessionFiles";
import { forgetFileHandle } from "@/lib/clipping/fileHandles";
import { campaignHref, clipsRecordingHref } from "@/lib/routes";
import { subscribeNavigation, takeNavigationFocus } from "@/lib/navigation-focus";
import { ClippingCapabilityGate, type DetectClippingSupport } from "../ClippingCapabilityGate";
import { ClippingUsage } from "../ClippingUsage";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { SkeletonGroup, SkeletonRow } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { OpenRecording, type CreateMediaRunner } from "../OpenRecording";

export const recordingsQueryKey = (clientId: string) => ["clip-recordings", clientId] as const;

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
            <SkeletonGroup label="Clips" message="Loading recordings." className="border-t border-border">
              <SkeletonRow className="px-0" />
              <SkeletonRow className="px-0" />
              <SkeletonRow className="px-0" />
            </SkeletonGroup>
          ) : query.isError && !query.data ? (
            <InlineAlert
              tone="danger"
              action={{ type: "button", onClick: () => void query.refetch(), children: "Try again" }}
            >
              The recordings could not be loaded. Check your connection and try again.
            </InlineAlert>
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
              <InlineAlert tone="act" live className="mb-4">
                The list could not be refreshed. It may be out of date.
              </InlineAlert>
            )}
            <ul className="grid min-w-0 gap-3" aria-busy={query.isFetching || undefined}>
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
                    // The remembered file handle (never the bytes) goes with the recording.
                    void forgetFileHandle(recording.id);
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
  const deleteButtonRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const keepButtonRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const status = recordingStatusText(recording);
  const badge = recordingDisplayStatus(recording.status);
  const { links: campaignLinks, more: moreCampaigns } = recordingCampaignLinks(recording);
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
    <Card as="li" padding="md" aria-labelledby={titleId} className="min-w-0 sm:p-5">
      <div className="flex min-w-0 flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-1 items-start gap-4">
          {/* Hidden: the title names the recording and the meta line gives its length. */}
          <div aria-hidden="true" className="shrink-0">
            <MediaThumb
              kind="video"
              size="sm"
              index={1}
              total={1}
              durationSeconds={recording.duration_seconds}
            />
          </div>
          <div className="min-w-0 flex-1">
            <h3 id={titleId} className="min-w-0 break-words text-base font-semibold text-ink [overflow-wrap:anywhere]">
              {href ? (
                <Link href={href} className="underline-offset-4 hover:underline">
                  {recording.file_name}
                </Link>
              ) : (
                recording.file_name
              )}
            </h3>
            <p className="mt-1 text-xs text-graphite">
              {formatRecordingDuration(recording.duration_seconds)}
              {created ? ` · Added ${created}` : ""}
            </p>
            <p className="mt-3 flex flex-wrap items-center gap-2 text-sm">
              <StatusBadge domain="recording" status={badge.key} />
              <span className="text-graphite">{clipCountsLine(recording.clip_counts)}</span>
            </p>
            {status.detail && <p className="mt-2 text-sm text-graphite text-pretty">{status.detail}</p>}
            {campaignLinks.length > 0 && (
              <ul className="mt-2 flex flex-col gap-1 text-sm" aria-label="Campaigns using its clips">
                {campaignLinks.map((campaign, i) => (
                  <li key={campaign.id} className="min-w-0 break-words [overflow-wrap:anywhere]">
                    <Link
                      href={campaignHref(campaign.id)}
                      className="inline-flex min-h-11 items-center font-medium text-ink underline underline-offset-4 hover:text-graphite md:min-h-0"
                    >
                      In a Campaign: {campaign.title}
                    </Link>
                    {moreCampaigns > 0 && i === campaignLinks.length - 1 && (
                      <span className="text-graphite"> {moreCampaignsText(moreCampaigns)}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        {!confirming && (
          <div className="flex shrink-0 flex-wrap gap-2">
            {href && (
              <Button href={href} size="sm" aria-describedby={titleId}>
                Open
              </Button>
            )}
            <Button
              ref={deleteButtonRef}
              type="button"
              variant="secondary"
              size="sm"
              iconStart={Trash2}
              onClick={startConfirm}
              aria-describedby={titleId}
            >
              Delete
            </Button>
          </div>
        )}
      </div>
      {confirming && (
        <div
          role="group"
          aria-labelledby={confirmId}
          className="mt-4 border-t border-border pt-4"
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
            <Button
              type="button"
              variant="danger"
              size="sm"
              onClick={() => void confirmDelete()}
              loading={deleting}
              loadingLabel="Deleting"
            >
              Delete recording
            </Button>
            <Button
              ref={keepButtonRef}
              type="button"
              variant="secondary"
              size="sm"
              onClick={cancel}
              disabled={deleting}
            >
              Keep it
            </Button>
          </div>
          {error && (
            <p role="alert" className="mt-2 text-sm text-danger">
              {error}
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
