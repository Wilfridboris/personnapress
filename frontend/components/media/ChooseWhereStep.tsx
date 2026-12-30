"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Button, type ButtonProps } from "@/components/ui/Button";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { Field } from "@/components/ui/Field";
import { InlineAlert, type InlineAlertTone } from "@/components/ui/InlineAlert";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { MEDIA_FLOW_PATH, type MediaStepTwoProps } from "@/components/media/MediaFlow";
import { APIError } from "@/lib/api";
import { isPaymentDueStatus, planBlockedReason, planBlockedStatusFromError } from "@/lib/plans/blocked";
import { BILLING_HREF } from "@/lib/plans/links";
import { mediaStagingApi, type MediaStagingApi } from "@/lib/mediaStagingApi";
import {
  EMPTY_CHOICES,
  NOTE_MAX_LENGTH,
  batchKey,
  clearMediaChoices,
  readMediaChoices,
  writeMediaChoices,
  type MediaChoices,
} from "@/lib/mediaChoicesSession";
import { connectionsHref } from "@/lib/oauthState";
import { campaignHref } from "@/lib/routes";
import type { MediaPlanResponse, MediaPlanRow, PostFormat } from "@/lib/types";

/** The counter shows from 90% of the note limit. */
const NOTE_COUNTER_FROM = Math.floor(NOTE_MAX_LENGTH * 0.9);

const NOTE_CLASS =
  "w-full resize-y border-0 border-b border-ink bg-transparent px-0 py-2 font-mono text-sm text-ink placeholder:text-graphite focus:border-b-2 focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink min-h-[6rem]";

const PLANS_HREF = "/account#choose-plan";
const GENERIC_CREATE_ERROR = "The Campaign could not be made. Check your connection and try again.";
const GENERIC_PLAN_ERROR = "Where this media can go could not be checked. Try again.";
/** Server refusals that mean the choices no longer match the platforms: check again. */
const REPLAN_CODES = new Set([
  "FORMAT_DOES_NOT_FIT",
  "PLATFORM_NOT_CONNECTED",
  "PLATFORM_CHOSEN_TWICE",
  "TEXT_ONLY_UNAVAILABLE",
  "NO_MEDIA_PLATFORM",
]);
/** Refusals about the files themselves: go back to step 1. */
const FILE_CODES = new Set(["STAGED_FILE_EXPIRED", "STAGED_FILE_FORBIDDEN", "MEDIA_TOO_MANY", "MEDIA_DUPLICATE"]);

export interface ChooseWhereStepProps extends MediaStepTwoProps {
  /** Injected in tests. */
  api?: Pick<MediaStagingApi, "plan" | "create">;
}

/** True when the media can go to this platform in at least one format. */
export const rowFits = (row: MediaPlanRow) => row.formats.length > 0;

/** The row can be chosen: with the media, or as text only. */
const rowChoosable = (row: MediaPlanRow) => rowFits(row) || row.text_only;

/** Ticked: the person's own choice, else ticked when the plan chose a format. */
export function isRowTicked(row: MediaPlanRow, choices: Pick<MediaChoices, "picked">): boolean {
  if (!rowChoosable(row)) return false;
  return choices.picked[row.platform] ?? (rowFits(row) && row.chosen_format !== null);
}

/** The format for a fitting row: the person's choice when it still fits, else the plan's. */
export function rowFormat(row: MediaPlanRow, choices: Pick<MediaChoices, "formats">): PostFormat | null {
  if (!rowFits(row)) return null;
  const own = choices.formats[row.platform];
  if (own && row.formats.some((f) => f.post_format === own)) return own as PostFormat;
  return row.chosen_format ?? row.formats[0].post_format;
}

const formatLabel = (row: MediaPlanRow, format: PostFormat | null) =>
  row.formats.find((f) => f.post_format === format)?.label ?? null;

/** "Instagram, Reel", "Threads, Text only" with the reason, or not choosable with the reason. */
export function platformOption(row: MediaPlanRow, choices: Pick<MediaChoices, "formats">): ChoiceOption<string> {
  const icon = <PlatformIcon platform={row.platform} className="size-4" color="mono" />;
  if (rowFits(row)) {
    const label = formatLabel(row, rowFormat(row, choices));
    return { value: row.platform, label: label ? `${row.label}, ${label}` : row.label, icon };
  }
  const reason = row.reason ?? `This media does not fit ${row.label}.`;
  if (row.text_only) return { value: row.platform, label: `${row.label}, Text only`, hint: reason, icon };
  return { value: row.platform, label: row.label, disabledReason: reason, icon };
}

/** "Facebook", "Facebook or Threads", "X, Facebook or Threads". */
export function orList(labels: string[]): string {
  if (labels.length <= 1) return labels[0] ?? "";
  return `${labels.slice(0, -1).join(", ")} or ${labels[labels.length - 1]}`;
}

/** Why "Write posts" is unavailable, or undefined when it is not. */
export function writePostsReason(rows: MediaPlanRow[], choices: Pick<MediaChoices, "picked">, processingCount: number): string | undefined {
  if (processingCount > 0) {
    return processingCount === 1
      ? "Wait until the video is checked."
      : `Wait until the ${processingCount} videos are checked.`;
  }
  if (rows.length === 0) return "Connect a platform to post this media.";
  if (!rows.some(rowFits)) return "None of your connected platforms takes this media. Connect another platform or change the files.";
  if (!rows.some((r) => rowFits(r) && isRowTicked(r, choices))) return "Choose at least one platform that takes the media.";
  return undefined;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/**
 * "Posting 2 images and 1 video." for the files that will be sent (ready
 * ones), saying when a video is still being checked and not included yet.
 */
export function postingLine(staging: Pick<MediaStepTwoProps["staging"], "readyItems" | "processingCount">): string | null {
  const images = staging.readyItems.filter((i) => i.kind === "image").length;
  const videos = staging.readyItems.length - images;
  const parts = [images ? plural(images, "image") : null, videos ? plural(videos, "video") : null].filter(Boolean);
  if (!parts.length) return null;
  const waiting = staging.processingCount;
  const tail = !waiting
    ? ""
    : waiting === 1
      ? " A video is still being checked; it joins when it is ready."
      : ` ${waiting} videos are still being checked; they join when they are ready.`;
  return `Posting ${parts.join(" and ")}.${tail}`;
}

/** The expired tokens a 410 names (`error.tokens`), or null when it names none. */
export function expiredTokensOf(err: APIError): string[] | null {
  const own = (err as APIError & { tokens?: unknown }).tokens;
  const raw = Array.isArray(own) ? own : Array.isArray(err.detail?.tokens) ? (err.detail?.tokens as unknown[]) : null;
  const tokens = raw?.filter((t): t is string => typeof t === "string" && t.length > 0) ?? [];
  return tokens.length ? tokens : null;
}

/** "A file expired." or "3 files expired." with the way back. */
export function expiredMessage(count: number | null): string {
  return !count || count === 1
    ? "A file expired before it could be posted. Go back and add it again."
    : `${count} files expired before they could be posted. Go back and add them again.`;
}

/** What a sign-in that returned here connected, by provider key. */
const CONNECTED_LINES: Record<string, string> = {
  x: "X is connected.",
  linkedin: "LinkedIn is connected.",
  meta: "Facebook and Instagram are connected.",
  threads: "Threads is connected.",
  youtube: "YouTube is connected.",
};

interface Problem {
  tone: InlineAlertTone;
  title?: string;
  message: string;
  action?: "back" | "plans" | "billing" | "replan" | "retry";
  /** A new key remounts the alert, so the same error is announced again. */
  seq: number;
}

/**
 * Step 2 of "Post my media" (kit 5.3): one row per connected platform from the
 * plan (formats and reasons come from the backend), a format per fitting row,
 * the connections line, the note and "Write posts". On success the batch is
 * cleared and the Campaign page opens (step 3) with its post text being written.
 */
export function ChooseWhereStep({
  clientId,
  staging,
  onBack,
  headingRef,
  announce,
  api = mediaStagingApi,
}: ChooseWhereStepProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const uid = useId();
  const headingId = `${uid}-heading`;
  const tokens = staging.readyTokens;
  const batch = batchKey(tokens);
  // Choices belong to this batch of files: saved ones for another batch are ignored.
  const [choices, setChoices] = useState<MediaChoices>(() => readMediaChoices(clientId, batch));
  const [seenBatch, setSeenBatch] = useState(batch);
  if (seenBatch !== batch) {
    // A file joined, expired or left: start from the plan's defaults, keep the note.
    setSeenBatch(batch);
    setChoices((prev) => ({ ...EMPTY_CHOICES, note: prev.note }));
  }
  // The line after a sign-in that started here ("Threads is connected.").
  const [connectedLine, setConnectedLine] = useState<string | null>(
    () => CONNECTED_LINES[searchParams.get("connected") ?? ""] ?? null,
  );
  /** Files the server called expired, for the alert with the way back. */
  const [expiredCount, setExpiredCount] = useState<number | null | undefined>(undefined);
  const [submitting, setSubmitting] = useState(false);
  const [opening, setOpening] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const busy = useRef(false);
  const problemSeq = useRef(0);

  // Kept for the trip to Connections and the OAuth round trip.
  useEffect(() => {
    if (!opening) writeMediaChoices(clientId, batch, choices);
  }, [clientId, batch, choices, opening]);

  // The return from a sign-in has done its job: keep a plain step 2 address,
  // so a reload does not say "connected" again.
  useEffect(() => {
    if (searchParams.get("connected") || searchParams.get("client")) {
      router.replace(`${MEDIA_FLOW_PATH}?step=2`, { scroll: false });
    }
    // Once, on arrival.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Drops the files a 410 names (all past their time when it names none); returns how many it named. */
  const dropExpired = (err: APIError): number | null => {
    const named = expiredTokensOf(err);
    if (named) staging.markExpired(named);
    else staging.markExpired();
    const count = named?.length ?? null;
    setExpiredCount(count);
    return count;
  };
  const plan = useQuery<MediaPlanResponse, unknown>({
    queryKey: ["media-plan", clientId, tokens],
    queryFn: async () => {
      try {
        return await api.plan(clientId, tokens);
      } catch (err) {
        // Drop the files the server says ran out; the plan asks again with the rest.
        if (err instanceof APIError && err.code === "STAGED_FILE_EXPIRED") dropExpired(err);
        throw err;
      }
    },
    enabled: tokens.length > 0 && !opening,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

  const rows = plan.data?.platforms ?? [];
  const unconnected = plan.data?.unconnected ?? [];
  const ticked = rows.filter((r) => isRowTicked(r, choices)).map((r) => r.platform);
  const reason = writePostsReason(rows, choices, staging.processingCount);
  const posting = postingLine(staging);

  const choose = (next: string[]) => {
    setChoices((prev) => {
      const picked = { ...prev.picked };
      for (const row of rows) {
        const was = isRowTicked(row, prev);
        const now = next.includes(row.platform);
        if (was !== now) picked[row.platform] = now;
      }
      return { ...prev, picked };
    });
  };

  const show = (p: Omit<Problem, "seq">) => {
    problemSeq.current += 1;
    setProblem({ ...p, seq: problemSeq.current });
  };

  function showCreateError(err: unknown) {
    if (!(err instanceof APIError)) return show({ tone: "danger", message: GENERIC_CREATE_ERROR });
    const blockedStatus = planBlockedStatusFromError(err);
    if (blockedStatus) {
      // Refetch the plan so the upgrade banner shows.
      void queryClient.invalidateQueries({ queryKey: ["subscription"] });
      return show({
        tone: "act",
        title: planBlockedReason(blockedStatus) ?? undefined,
        message: `${err.message || planBlockedReason(blockedStatus, "long")} Nothing was created.`,
        // A payment due is fixed in Billing, not by choosing a plan.
        action: isPaymentDueStatus(blockedStatus) ? "billing" : "plans",
      });
    }
    if (err.code === "CAMPAIGN_LIMIT_EXCEEDED") {
      return show({
        tone: "act",
        title: "Campaign limit reached.",
        message: `${err.message} Nothing was created.`,
        action: "plans",
      });
    }
    if (err.code === "STAGED_FILE_EXPIRED") {
      // The expiry alert says how many and offers the way back.
      dropExpired(err);
      return;
    }
    if (FILE_CODES.has(err.code ?? "")) return show({ tone: "danger", message: err.message, action: "back" });
    if (REPLAN_CODES.has(err.code ?? "")) {
      void plan.refetch();
      return show({ tone: "danger", message: `${err.message} The platforms were checked again.` });
    }
    show({ tone: "danger", message: err.message || GENERIC_CREATE_ERROR });
  }

  async function writePosts() {
    if (busy.current || reason || !plan.data) return;
    busy.current = true;
    setSubmitting(true);
    setProblem(null);
    setExpiredCount(undefined);
    const chosen = rows.filter((r) => isRowTicked(r, choices));
    try {
      const created = await api.create(clientId, {
        items: tokens,
        platforms: chosen.filter(rowFits).map((r) => ({ platform: r.platform, post_format: rowFormat(r, choices) as PostFormat })),
        text_only: chosen.filter((r) => !rowFits(r)).map((r) => r.platform),
        note: choices.note.trim(),
      });
      setOpening(true);
      clearMediaChoices(clientId);
      staging.clear();
      // A new Campaign: the Dashboard and the Content list change.
      void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      announce("Campaign made. Opening it while the post text is written.");
      router.push(campaignHref(created.campaign_id));
    } catch (err) {
      busy.current = false;
      setSubmitting(false);
      showCreateError(err);
    }
  }

  const heading = (
    <h2 id={headingId} ref={headingRef} tabIndex={-1} className="font-body text-base font-semibold text-ink focus:outline-none">
      Choose where it goes
    </h2>
  );

  const backButton = (
    <Button variant="secondary" iconStart={ArrowLeft} onClick={onBack} disabled={submitting}>
      Back
    </Button>
  );

  if (opening) {
    return (
      <section aria-labelledby={headingId} className="space-y-4">
        {heading}
        <p className="text-sm text-ink">Campaign made. Opening it.</p>
      </section>
    );
  }

  const notices = (
    <>
      {connectedLine && (
        <InlineAlert
          tone="info"
          action={{ children: "Dismiss", variant: "quiet", size: "sm", onClick: () => setConnectedLine(null) }}
        >
          {connectedLine}
        </InlineAlert>
      )}
      {expiredCount !== undefined && (
        <InlineAlert tone="danger" action={{ children: "Back to Add media", onClick: onBack }}>
          {expiredMessage(expiredCount)}
        </InlineAlert>
      )}
    </>
  );

  if (tokens.length === 0) {
    return (
      <section aria-labelledby={headingId} className="space-y-4">
        {heading}
        {notices}
        <p className="text-sm text-ink text-pretty" role="status">
          {staging.processingCount > 0
            ? "Your video is still being checked. The platforms show here when it is ready."
            : "Nothing to post yet. Go back and add an image or a video."}
        </p>
        {backButton}
      </section>
    );
  }

  const planError = plan.error;
  // An expired file has its own alert above (with the way back).
  const planProblem =
    planError instanceof APIError && planError.code === "STAGED_FILE_EXPIRED"
      ? null
      : planError instanceof APIError && planError.code === "STAGED_FILE_FORBIDDEN"
      ? { message: planError.message, back: true }
      : planError
        ? { message: planError instanceof APIError && planError.message ? planError.message : GENERIC_PLAN_ERROR, back: false }
        : null;

  const problemAction = (p: Problem): ButtonProps | undefined => {
    if (p.action === "plans") return { children: "See plans", href: PLANS_HREF };
    if (p.action === "billing") return { children: "Update payment", href: BILLING_HREF };
    if (p.action === "back") return { children: "Back to Add media", onClick: onBack };
    return undefined;
  };

  return (
    <section aria-labelledby={headingId} className="space-y-6">
      <div className="space-y-1">
        {heading}
        {posting && <p className="text-sm text-graphite text-pretty">{posting}</p>}
      </div>

      {notices}

      {plan.isPending ? (
        <SkeletonGroup label="Platforms" className="space-y-2">
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
        </SkeletonGroup>
      ) : planError instanceof APIError && planError.code === "STAGED_FILE_EXPIRED" ? null : planProblem ? (
        <InlineAlert
          tone="danger"
          action={
            planProblem.back
              ? { children: "Back to Add media", onClick: onBack }
              : { children: "Try again", onClick: () => void plan.refetch() }
          }
        >
          {planProblem.message}
        </InlineAlert>
      ) : (
        <div className="space-y-6">
          {rows.length > 0 ? (
            <ChoiceGroup
              multiple
              label="Platforms"
              layout="cards"
              options={rows.map((r) => platformOption(r, choices))}
              value={ticked}
              disabled={submitting}
              onChange={choose}
            />
          ) : (
            <p className="text-sm text-ink">No platform is connected for this Client yet.</p>
          )}

          {rows
            .filter((r) => r.formats.length > 1 && ticked.includes(r.platform))
            .map((r) => (
              <ChoiceGroup
                key={r.platform}
                label={`${r.label} format`}
                layout="segmented"
                options={r.formats.map((f) => ({ value: f.post_format, label: f.label }))}
                value={rowFormat(r, choices)}
                disabled={submitting}
                onChange={(format) => setChoices((prev) => ({ ...prev, formats: { ...prev.formats, [r.platform]: format } }))}
              />
            ))}

          {unconnected.length > 0 && (
            <p className="text-sm text-graphite text-pretty">
              <Link
                href={connectionsHref(clientId, "media")}
                className="inline-flex min-h-11 items-center text-ink underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink md:min-h-0"
              >
                Connect {orList(unconnected.map((u) => u.label))}
              </Link>{" "}
              to post there.
            </p>
          )}
        </div>
      )}

      <Field
        id={`${uid}-note`}
        label="Anything to say about it?"
        hint="Optional. What it shows, who it is for, or what the posts should say."
        counter={choices.note.length >= NOTE_COUNTER_FROM ? { value: choices.note.length, max: NOTE_MAX_LENGTH } : undefined}
      >
        <textarea
          rows={4}
          maxLength={NOTE_MAX_LENGTH}
          value={choices.note}
          disabled={submitting}
          onChange={(e) => {
            const note = e.target.value.slice(0, NOTE_MAX_LENGTH);
            setChoices((prev) => ({ ...prev, note }));
          }}
          className={NOTE_CLASS}
        />
      </Field>

      {problem && (
        <InlineAlert key={problem.seq} tone={problem.tone} title={problem.title} live action={problemAction(problem)}>
          {problem.message}
        </InlineAlert>
      )}

      <div className="flex flex-col gap-3 border-t border-border pt-4">
        <p className="text-sm text-graphite text-pretty">
          This step does not publish anything. The Campaign waits for approval.
        </p>
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-start sm:justify-between">
          {backButton}
          <Button
            loading={submitting}
            loadingLabel="Writing posts"
            disabledReason={plan.data ? reason : plan.isPending ? "Checking where this media can go." : "Check where this media can go first."}
            onClick={() => void writePosts()}
          >
            Write posts
          </Button>
        </div>
      </div>
    </section>
  );
}
