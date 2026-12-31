"use client";

import { useEffect, useId, useRef, useState, type Ref } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CircleAlert, Megaphone, Upload, X } from "lucide-react";
import { APIError, campaignsApi } from "@/lib/api";
import { campaignListTitle } from "@/lib/campaignTitle";
import type { Clip } from "@/lib/clipping/clipsApi";
import {
  clipCampaignApi,
  type ClipCampaignApi,
  type ClipCampaignCreated,
  type ClipCampaignPreview,
} from "@/lib/clipping/campaignApi";
import { campaignHref } from "@/lib/routes";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { Button } from "@/components/ui/Button";

export interface ClipCampaignActionProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  onClipChange: (clip: Clip) => void;
  api?: ClipCampaignApi;
  /** s41: shows the Export step, offered while the clip has no fresh export. */
  onShowExport?: () => void;
  /** The linked Campaign's title for "In a Campaign: {title}" (tests inject a fake). */
  loadCampaignTitle?: (campaignId: string) => Promise<string>;
}

/** The linked Campaign was deleted. */
function isGone(err: unknown): boolean {
  return err instanceof APIError && err.status === 404;
}

const defaultLoadCampaignTitle = async (campaignId: string) => campaignListTitle(await campaignsApi.get(campaignId));

type Step =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "confirm"; preview: ClipCampaignPreview; chosen: string[]; problem?: string; problemCount?: number }
  | { kind: "creating"; preview: ClipCampaignPreview; chosen: string[] }
  | { kind: "created"; campaignId: string; summary: string }
  | { kind: "linked"; campaignId: string }
  | { kind: "error"; message: string };

type FocusTarget = "start" | "confirm" | "open" | null;

const GENERIC_ERROR = "The Campaign could not be made. Try again in a moment.";
const NONE_CHOSEN = "Choose at least one platform that takes the video.";

/** "Video on Instagram Reel. Text only on LinkedIn. " for the created status line (Story 31.12). */
export function createdSummary(created: ClipCampaignCreated): string {
  const video = created.platforms.map((p) => p.label);
  const text = (created.text_only ?? []).map((p) => p.label);
  return `${video.length ? `Video on ${video.join(", ")}. ` : ""}${text.length ? `Text only on ${text.join(", ")}. ` : ""}`;
}

/**
 * One option per connected platform: video platforms first, then the ones the
 * video does not fit, as text only with the reason, or not choosable with it.
 */
export function platformOptions(preview: ClipCampaignPreview): ChoiceOption<string>[] {
  return [
    ...preview.platforms.map((p) => ({ value: p.platform, label: p.label, hint: "With the video" })),
    ...preview.skipped.map((s) =>
      s.text_only
        ? { value: s.platform, label: s.label, hint: `Text only, without the video. ${s.reason}` }
        : {
            value: s.platform,
            label: s.label,
            disabledReason:
              s.platform === "youtube"
                ? `${s.reason} YouTube cannot post text alone.`
                : `Cannot post text alone. ${s.reason}`,
          }
    ),
  ];
}

/** Video platforms the clip fits are ticked by default; text-only ones and YouTube are not. */
export function defaultChosenPlatforms(preview: ClipCampaignPreview): string[] {
  return preview.platforms.map((p) => p.platform).filter((platform) => platform !== "youtube");
}

/**
 * The Post step (s41): "Make a Campaign from this clip" for an exported, fresh
 * clip (Story 31.10), or "Export the clip first." with a way to the Export
 * step. A clip in a Campaign reads "In a Campaign: {title}" (kit 2.5). The
 * Campaign is made after a small confirm
 * step with a checkbox per connected platform (Story 31.12): platforms the
 * video fits are ticked; platforms it does not fit are unticked and marked
 * "text only" with the plain reason (and disabled when they cannot post text
 * alone). At least one video platform must stay ticked. Then a bounded status
 * line while the Campaign is made, then a link to open it. A clip already in a Campaign shows "Open Campaign" instead. Focus
 * follows every step so keyboard and screen reader users keep their place.
 */
export function ClipCampaignAction({
  clientId,
  recordingId,
  clip,
  onClipChange,
  api = clipCampaignApi,
  onShowExport,
  loadCampaignTitle = defaultLoadCampaignTitle,
}: ClipCampaignActionProps) {
  const headingId = useId();
  const confirmHeadingRef = useRef<HTMLHeadingElement>(null);
  const startRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const openRef = useRef<HTMLAnchorElement | HTMLButtonElement>(null);
  const focusNext = useRef<FocusTarget>(null);
  const queryClient = useQueryClient();
  const [step, setStep] = useState<Step>({ kind: "idle" });
  const [seenClip, setSeenClip] = useState(clip.id);
  if (seenClip !== clip.id) {
    setSeenClip(clip.id);
    setStep({ kind: "idle" });
  }

  // Move focus once the step's elements are on screen.
  useEffect(() => {
    const target = focusNext.current;
    if (!target) return;
    focusNext.current = null;
    if (target === "confirm") confirmHeadingRef.current?.focus();
    else if (target === "open") openRef.current?.focus();
    else startRef.current?.focus();
  }, [step]);

  const exported = clip.export_state === "exported";
  const linked = clip.campaign_id;
  // The linked Campaign's title, read once per Campaign (kept in the query cache).
  const titleQuery = useQuery({
    queryKey: ["clip-campaign-title", linked],
    queryFn: () => loadCampaignTitle(linked as string),
    enabled: !!linked,
    retry: (count, err) => !isGone(err) && count < 1,
    staleTime: 60_000,
  });
  const linkedTitle = linked ? (titleQuery.data ?? null) : null;
  const campaignGone = !!linked && isGone(titleQuery.error);

  const heading = (
    <h3 id={headingId} className="text-base font-semibold text-ink">
      Campaign
    </h3>
  );
  const goToExport = onShowExport ? (
    <Button variant="secondary" size="sm" iconStart={Upload} onClick={onShowExport}>
      Go to Export
    </Button>
  ) : null;

  if (clip.status === "discarded" && !linked) {
    return (
      <section aria-labelledby={headingId} className="space-y-3">
        {heading}
        <p className="text-sm text-ink">This clip was discarded. Restore it to post it.</p>
      </section>
    );
  }
  if (!exported && !linked) {
    const line =
      clip.export_state === "exporting"
        ? "The export is running."
        : clip.export_state === "failed"
          ? "The export failed. Export again."
          : "Export the clip first.";
    return (
      <section aria-labelledby={headingId} className="space-y-3">
        {heading}
        <p className="text-sm text-ink">{line}</p>
        {goToExport}
      </section>
    );
  }

  const go = (next: Step, focus: FocusTarget) => {
    focusNext.current = focus;
    setStep(next);
  };

  const showLinked = (preview: ClipCampaignPreview) => {
    onClipChange(preview.clip ?? { ...clip, campaign_id: preview.campaign_id });
    go({ kind: "linked", campaignId: preview.campaign_id as string }, "open");
  };

  const openConfirm = async () => {
    if (step.kind === "loading") return;
    setStep({ kind: "loading" });
    try {
      const preview = await api.preview(clientId, recordingId, clip.id);
      if (preview.campaign_id) return showLinked(preview);
      if (!preview.can_create) return go({ kind: "error", message: preview.refusal?.message ?? GENERIC_ERROR }, "start");
      go({ kind: "confirm", preview, chosen: defaultChosenPlatforms(preview) }, "confirm");
    } catch (err) {
      go({ kind: "error", message: err instanceof APIError ? err.message : GENERIC_ERROR }, "start");
    }
  };

  const create = async (preview: ClipCampaignPreview, chosen: string[]) => {
    const videoChosen = preview.platforms.some((p) => chosen.includes(p.platform));
    if (!videoChosen) {
      // A new key remounts the alert, so a second click is announced again.
      const count = step.kind === "confirm" ? (step.problemCount ?? 0) + 1 : 1;
      setStep({ kind: "confirm", preview, chosen, problem: NONE_CHOSEN, problemCount: count });
      return;
    }
    setStep({ kind: "creating", preview, chosen });
    try {
      const created = await api.create(clientId, recordingId, clip.id, chosen);
      // A new Campaign: the Dashboard and the Content list change.
      void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      onClipChange(created.clip);
      go({ kind: "created", campaignId: created.campaign_id, summary: createdSummary(created) }, "open");
    } catch (err) {
      if (err instanceof APIError && err.code === "CLIP_ALREADY_IN_CAMPAIGN") {
        // Another click or tab made it first: link to that Campaign.
        try {
          const latest = await api.preview(clientId, recordingId, clip.id);
          if (latest.campaign_id) return showLinked(latest);
        } catch {
          // Fall through to the plain message.
        }
      }
      go({ kind: "error", message: err instanceof APIError ? err.message : GENERIC_ERROR }, "start");
    }
  };

  const choose = (chosen: string[]) => {
    if (step.kind !== "confirm") return;
    setStep({ kind: "confirm", preview: step.preview, chosen });
  };

  const status =
    step.kind === "loading"
      ? "Checking where this video can go."
      : step.kind === "creating"
        ? "Making the Campaign and attaching the video."
        : step.kind === "created"
          ? `Campaign made. ${step.summary}Its post text is being written in the Client voice.`
          : step.kind === "linked"
            ? "This clip is already in a Campaign."
            : "";

  const openHref =
    step.kind === "created" || step.kind === "linked" ? campaignHref(step.campaignId) : linked ? campaignHref(linked) : null;

  return (
    <section aria-labelledby={headingId} className="space-y-3">
      {heading}

      {step.kind === "created" && openHref ? (
        <Button ref={openRef} href={openHref} variant="primary" iconEnd={ArrowRight}>
          Open Campaign
        </Button>
      ) : campaignGone && step.kind !== "linked" ? (
        <p className="text-sm text-ink">This Campaign no longer exists.</p>
      ) : openHref ? (
        <p className="text-sm text-ink">
          In a Campaign:{" "}
          <Link
            ref={openRef as Ref<HTMLAnchorElement>}
            href={openHref}
            aria-label={linkedTitle ? undefined : "Open Campaign"}
            className="font-medium underline underline-offset-4 hover:no-underline"
          >
            {linkedTitle ?? "Open Campaign"}
          </Link>
        </p>
      ) : clip.export_stale ? (
        <div className="space-y-3">
          <p className="text-sm text-ink">Export the clip again to make a Campaign from it.</p>
          {goToExport}
        </div>
      ) : step.kind === "confirm" || step.kind === "creating" ? (
        <div
          role="group"
          aria-labelledby={`${headingId}-confirm`}
          className="space-y-3 border-[1.5px] border-ink p-3 shadow-[4px_4px_0px_#111111]"
          onKeyDown={(e) => {
            if (e.key === "Escape" && step.kind === "confirm") {
              e.stopPropagation();
              go({ kind: "idle" }, "start");
            }
          }}
        >
          <h4
            id={`${headingId}-confirm`}
            ref={confirmHeadingRef}
            tabIndex={-1}
            className="text-sm font-medium text-ink focus-visible:outline-none"
          >
            Make a Campaign from this clip
          </h4>
          <div className="min-w-0 space-y-2">
            <ChoiceGroup
              multiple
              label="Choose where it goes"
              layout="cards"
              options={platformOptions(step.preview)}
              value={step.chosen}
              disabled={step.kind === "creating"}
              onChange={choose}
            />
            {step.kind === "confirm" && step.problem && (
              <p key={step.problemCount} role="alert" className="flex items-start gap-2 text-sm text-ink">
                <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{step.problem}</span>
              </p>
            )}
          </div>
          <p className="text-sm text-ink/80 text-pretty">
            This step does not publish anything. The Campaign waits for approval. We delete videos 7 days after they are
            posted. To keep a copy, use Download in the Export step.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button
              variant="primary"
              loading={step.kind === "creating"}
              loadingLabel="Creating"
              onClick={() => {
                if (step.kind === "confirm") void create(step.preview, step.chosen);
              }}
            >
              Create Campaign
            </Button>
            <Button
              variant="secondary"
              iconStart={X}
              aria-disabled={step.kind === "creating" || undefined}
              onClick={() => {
                if (step.kind === "confirm") go({ kind: "idle" }, "start");
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <Button
          ref={startRef}
          variant="primary"
          iconStart={Megaphone}
          loading={step.kind === "loading"}
          onClick={() => void openConfirm()}
        >
          Make a Campaign from this clip
        </Button>
      )}

      <p aria-live="polite" role="status" className="min-h-6 max-w-full font-mono text-sm text-ink text-pretty">
        {status}
      </p>
      {step.kind === "error" && (
        <p role="alert" className="flex items-start gap-2 text-sm text-ink">
          <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>{step.message}</span>
        </p>
      )}
    </section>
  );
}
