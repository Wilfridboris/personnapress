"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { ArrowRight, CircleAlert, Megaphone, X } from "lucide-react";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import {
  clipCampaignApi,
  type ClipCampaignApi,
  type ClipCampaignCreated,
  type ClipCampaignPreview,
} from "@/lib/clipping/campaignApi";
import { campaignHref } from "@/lib/routes";

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 aria-disabled:opacity-50";
const PRIMARY = `${BUTTON} bg-ink text-white hover:bg-ink/85`;
const SECONDARY = `${BUTTON} bg-white text-ink hover:bg-ink/5`;

export interface ClipCampaignActionProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  onClipChange: (clip: Clip) => void;
  api?: ClipCampaignApi;
}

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

/** Video platforms the clip fits are ticked by default; text-only ones are not. */
export function defaultChosenPlatforms(preview: ClipCampaignPreview): string[] {
  return preview.platforms.map((p) => p.platform);
}

/**
 * "Create Campaign" for an exported, fresh clip (Story 31.10): a small confirm
 * step with a checkbox per connected platform (Story 31.12): platforms the
 * video fits are ticked; platforms it does not fit are unticked and marked
 * "text only" with the plain reason (and disabled when they cannot post text
 * alone). At least one video platform must stay ticked. Then a bounded status
 * line while the Campaign is made, then a link to open it. A clip already in a Campaign shows "Open Campaign" instead. Focus
 * follows every step so keyboard and screen reader users keep their place.
 */
export function ClipCampaignAction({ clientId, recordingId, clip, onClipChange, api = clipCampaignApi }: ClipCampaignActionProps) {
  const headingId = useId();
  const confirmHeadingRef = useRef<HTMLHeadingElement>(null);
  const startRef = useRef<HTMLButtonElement>(null);
  const openRef = useRef<HTMLAnchorElement>(null);
  const focusNext = useRef<FocusTarget>(null);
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
  if (clip.status === "discarded" || !exported) return null;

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

  const toggle = (platform: string, on: boolean) => {
    if (step.kind !== "confirm") return;
    const chosen = on
      ? [...step.chosen.filter((p) => p !== platform), platform]
      : step.chosen.filter((p) => p !== platform);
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
    <section aria-labelledby={headingId} className="space-y-3 border-t-[1.5px] border-ink pt-4">
      <h4 id={headingId} className="text-sm font-medium text-ink">
        Campaign
      </h4>

      {openHref ? (
        <div className="space-y-2">
          {step.kind !== "created" && step.kind !== "linked" && (
            <p className="text-sm text-ink">This clip is already in a Campaign.</p>
          )}
          <Link ref={openRef} href={openHref} className={step.kind === "created" ? PRIMARY : SECONDARY}>
            Open Campaign
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      ) : clip.export_stale ? (
        <p className="text-sm text-ink">Export the clip again to make a Campaign from it.</p>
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
          <h5
            id={`${headingId}-confirm`}
            ref={confirmHeadingRef}
            tabIndex={-1}
            className="text-sm font-medium text-ink focus-visible:outline-none"
          >
            Make a Campaign from this clip
          </h5>
          <fieldset className="min-w-0 space-y-2">
            <legend className="text-sm text-ink">Choose where it goes:</legend>
            <ul className="space-y-1">
              {step.preview.platforms.map((p) => (
                <PlatformChoice
                  key={p.platform}
                  id={`${headingId}-${p.platform}`}
                  label={p.label}
                  note="with the video"
                  checked={step.chosen.includes(p.platform)}
                  disabled={step.kind === "creating"}
                  onChange={(on) => toggle(p.platform, on)}
                />
              ))}
              {step.preview.skipped.map((s) => (
                <PlatformChoice
                  key={s.platform}
                  id={`${headingId}-${s.platform}`}
                  label={s.label}
                  note={s.text_only ? "text only, without the video" : "cannot post text alone"}
                  reason={s.reason}
                  checked={step.chosen.includes(s.platform)}
                  disabled={step.kind === "creating" || !s.text_only}
                  onChange={(on) => toggle(s.platform, on)}
                />
              ))}
            </ul>
            {step.kind === "confirm" && step.problem && (
              <p key={step.problemCount} role="alert" className="flex items-start gap-2 text-sm text-ink">
                <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{step.problem}</span>
              </p>
            )}
          </fieldset>
          <p className="text-sm text-ink/80">The Campaign waits for your approval. Nothing is published until you approve it.</p>
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              className={PRIMARY}
              aria-disabled={step.kind === "creating"}
              onClick={() => {
                if (step.kind === "confirm") void create(step.preview, step.chosen);
              }}
            >
              Create Campaign
            </button>
            <button
              type="button"
              className={SECONDARY}
              aria-disabled={step.kind === "creating"}
              onClick={() => {
                if (step.kind === "confirm") go({ kind: "idle" }, "start");
              }}
            >
              <X className="size-4" aria-hidden="true" />
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <button
          ref={startRef}
          type="button"
          className={SECONDARY}
          aria-disabled={step.kind === "loading"}
          onClick={() => void openConfirm()}
        >
          <Megaphone className="size-4" aria-hidden="true" />
          Create Campaign
        </button>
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

function PlatformChoice({
  id,
  label,
  note,
  reason,
  checked,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  note: string;
  reason?: string;
  checked: boolean;
  disabled: boolean;
  onChange: (on: boolean) => void;
}) {
  const reasonId = reason ? `${id}-reason` : undefined;
  return (
    <li className="min-w-0">
      <label
        htmlFor={id}
        className={`flex min-h-11 min-w-0 items-start gap-3 py-2 text-sm text-ink ${disabled ? "" : "cursor-pointer"}`}
      >
        <input
          id={id}
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-ink"
          checked={checked}
          disabled={disabled}
          aria-describedby={reasonId}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span className="min-w-0">
          <span className={disabled ? "font-medium text-ink/60" : "font-medium"}>{label}</span>
          <span className="text-ink/70"> ({note})</span>
          {reason && (
            <span id={reasonId} className="block text-ink/80 text-pretty">
              {reason}
            </span>
          )}
        </span>
      </label>
    </li>
  );
}
