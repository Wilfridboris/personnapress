"use client";

import { CircleAlert, CircleCheck, Loader2 } from "lucide-react";
import type { ReadyLine as ReadyLineValue } from "@/lib/readyLine";
import { ViewLiveLink } from "@/components/campaigns/ViewLiveLink";
import { cn } from "@/lib/utils";

/**
 * The proofreader's mark at a destination card's foot (kit 6.3): "Ready: ...",
 * "Not ready: ..." or the video wait, with its icon. The card's footer slot
 * holds the polite status region that announces it.
 */
export function ReadyLine({ line, className }: { line: ReadyLineValue; className?: string }) {
  const Icon = line.tone === "ready" ? CircleCheck : line.tone === "waiting" ? Loader2 : CircleAlert;
  return (
    <p data-ready-line={line.tone} className={cn("flex items-start gap-1.5 text-ink", className)}>
      <Icon
        aria-hidden="true"
        className={cn(
          "mt-0.5 size-3.5 shrink-0",
          line.tone === "ready" && "text-success",
          line.tone === "not_ready" && "text-danger",
          line.tone === "waiting" && "motion-safe:animate-spin",
        )}
      />
      <span>{line.text}</span>
    </p>
  );
}

/**
 * A published post's foot (s23): "Published Thu 18 Jun, 9:02 AM." and
 * "View live" when the platform gave a link.
 */
export function PublishedLine({
  at,
  permalink,
  storyPostedAt,
  platformName,
  notes,
  className,
}: {
  /** "Thu 18 Jun, 9:02 AM"; the sentence reads "Published." without it. */
  at?: string;
  permalink?: string | null;
  /** When a Story went out: its link goes after 24 hours. */
  storyPostedAt?: string | null;
  platformName?: string;
  /** YouTube only: more about the published post, a line each: who can watch it, for example. */
  notes?: string[];
  className?: string;
}) {
  if (!notes) {
    return (
      <p data-ready-line="published" className={cn("flex flex-wrap items-start gap-x-1.5 text-ink", className)}>
        <CircleCheck aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-success" />
        <span>{at ? `Published ${at}.` : "Published."}</span>
        <ViewLiveLink href={permalink} storyPostedAt={storyPostedAt} platformName={platformName} />
      </p>
    );
  }
  const line = (
    <p data-ready-line="published" className={cn("flex flex-wrap items-start gap-x-1.5 text-ink", className)}>
      {/* Together, so the icon never stands alone on a small screen. */}
      <span className="flex min-w-0 items-start gap-x-1.5">
        <CircleCheck aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-success" />
        <span>{at ? `Published ${at}.` : "Published."}</span>
      </span>
      <ViewLiveLink href={permalink} storyPostedAt={storyPostedAt} platformName={platformName} />
    </p>
  );
  return (
    <div className="space-y-1">
      {line}
      {notes.map((note) => (
        <p key={note} className="text-ink text-pretty md:pl-5">
          {note}
        </p>
      ))}
    </div>
  );
}
