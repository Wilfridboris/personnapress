"use client";

import { useId, useRef, useState, type FocusEvent, type ReactNode } from "react";
import { Check, CircleAlert, CircleCheck, Clock, Loader2 } from "lucide-react";
import { DisclosureButton, DisclosurePanel } from "@/components/ui/Disclosure";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { useStickyFooter } from "@/hooks/useStickyFooter";
import { cn } from "@/lib/utils";

/**
 * A chip's state:
 * - `ready`: the post can publish; the chip ticks and unticks;
 * - `not_ready` and `waiting`: the post cannot publish now; the chip still
 *   unticks (Publish now waits until it is unticked), and its ready-line
 *   sentence opens under the chips;
 * - `checking`, `unknown`, `reached`, `scheduled`: cannot be chosen (readiness
 *   loading, readiness not loaded, the platform already has this post, it has
 *   its own time already);
 * - `publishing`, `published`, `failed`, `skipped`: a Publish now on this
 *   page (s23): the post is being sent, went out ("View live" in `extra`),
 *   did not go out, or had nothing to send. Failed and skipped chips open
 *   their reason like a chip that is not ready.
 */
export type PublishChipState =
  | "ready"
  | "not_ready"
  | "waiting"
  | "checking"
  | "unknown"
  | "reached"
  | "scheduled"
  | "publishing"
  | "published"
  | "failed"
  | "skipped";

export interface PublishChipThumb {
  kind: "image" | "video";
  src: string | null;
  alt: string | null;
  durationSeconds?: number | null;
}

export interface PublishChipData {
  /** The publish destination: "instagram", "headless" (the Blog). */
  platform: string;
  /** "Instagram Reel", "Blog". */
  label: string;
  /** The account it goes to ("@fernhill"), shown where there is room. */
  account?: string;
  state: PublishChipState;
  /** The ready-line sentence, for a chip that is not ready or waiting. */
  reason?: string;
  /** The post's first media item; the platform icon shows without a picture of it. */
  thumb?: PublishChipThumb | null;
  /** Shows the post on the page, under the reason ("Go to Instagram post"). */
  goToPost?: { label: string; onClick: () => void };
  /** More after the label, for example a "View live" link. */
  extra?: ReactNode;
  /** Replaces the state's own words, for example "Uploading 40%" while publishing. */
  stateText?: string;
}

const BLOCK_TEXT: Partial<Record<PublishChipState, string>> = {
  checking: "Checking",
  unknown: "Readiness not loaded",
  reached: "Already published",
  scheduled: "Already scheduled",
  publishing: "Publishing",
  published: "Published",
  failed: "Failed",
  skipped: "Skipped",
};

/** States whose chip opens a reason sentence under the chips. */
const REASON_STATES: ReadonlySet<PublishChipState> = new Set(["not_ready", "waiting", "failed", "skipped"]);

/** The name of the button that opens a chip's reason. */
function reasonButtonName(chip: PublishChipData): string {
  if (chip.state === "failed") return `Why ${chip.label} failed`;
  if (chip.state === "skipped") return `Why ${chip.label} was skipped`;
  return `Why ${chip.label} is not ready`;
}

/** Room kept around a focused control: its label above it, the line under it. */
const FOCUS_ROOM = 32;

/**
 * Brings a focused control into the part of the bar that is on screen, above
 * its pinned buttons (`data-bar-pinned`). The browser does not: globals.css
 * moves the scroll box of everything in a sticky bar, so the page stays still
 * and the bar goes to its top. `before` is where it was scrolled to.
 */
function keepFocusInView({ currentTarget: bar, target }: FocusEvent<HTMLElement>, before: number) {
  const pinned = bar.querySelector("[data-bar-pinned]");
  // A dialog opened from the bar stands on its own, and the panel as a whole is `showInBar`'s to place.
  if (!bar.contains(target) || (pinned && target.contains(pinned))) return;
  // A press with the mouse is already on what it presses.
  if (pinned?.contains(target) || !target.matches(":focus-visible")) return;
  if (bar.scrollTop !== before) bar.scrollTop = before;
  const view = bar.getBoundingClientRect();
  const box = target.getBoundingClientRect();
  const below = box.bottom + FOCUS_ROOM - (pinned?.getBoundingClientRect().top ?? view.bottom);
  const above = view.top + FOCUS_ROOM - box.top;
  if (below > 0) bar.scrollTop += below;
  else if (above > 0) bar.scrollTop -= above;
}

/**
 * Brings a part of the bar that just opened into view, when `first`, what it is
 * about, does not stand between the top of the bar and its pinned buttons: all
 * of the panel, or from its first line on when it is taller than the bar. The
 * page itself stays where it is. Does nothing outside the publish bar.
 */
export function showInBar(panel: HTMLElement, first: HTMLElement) {
  const bar = panel.closest<HTMLElement>('[data-publish-bar=""]');
  if (!bar) return;
  const pinned = panel.querySelector("[data-bar-pinned]");
  const view = bar.getBoundingClientRect();
  const edge = pinned?.getBoundingClientRect().top ?? view.bottom;
  const box = first.getBoundingClientRect();
  if (box.top >= view.top && box.bottom <= edge) return;
  const end = (pinned?.previousElementSibling ?? panel).getBoundingClientRect().bottom - edge;
  const start = panel.getBoundingClientRect().top - view.top;
  bar.scrollTo({
    top: bar.scrollTop + Math.min(end, start),
    behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
  });
}

export interface PublishBarProps {
  /** One chip per included post (and the Blog); none in a status without a choice. */
  chips?: PublishChipData[];
  /** The ticked destinations. */
  selected?: ReadonlySet<string>;
  onToggleChip?: (platform: string) => void;
  /** True while chips cannot change (a publish is running). */
  chipsLocked?: boolean;
  /**
   * The chips' list name; "Publish results" while they follow a Publish now,
   * whose list is then announced politely as each post changes.
   */
  chipsLabel?: string;
  /** Announce chip changes (a running publish). */
  chipsLive?: boolean;
  /** What the bar says before the chips: "Campaign rejected.", the scheduled time. */
  summary?: ReactNode;
  /** The bar's buttons, primary last. */
  actions?: ReactNode;
  /** Panels under the bar: the schedule picker, the GitHub panel, results. */
  children?: ReactNode;
  /**
   * Drawn inside another bar (the republish options under the published
   * summary): not fixed, and the outer bar keeps the toast offset.
   */
  embedded?: boolean;
  className?: string;
}

/**
 * The Campaign page's sticky publish bar (kit 6.3, s22): one bar for every
 * status. Chips name each included post ("Instagram Reel") with its first
 * media item and its state; the actions sit on the right. It keeps toasts
 * above itself through `useStickyFooter`, which sets `--toast-bottom` and
 * `--sticky-bottom`; the page's scroll padding (globals.css) reads the latter
 * so a focused field is never under the bar (WCAG 2.4.11).
 */
export function PublishBar({
  chips = [],
  selected,
  onToggleChip,
  chipsLocked = false,
  chipsLabel = "Posts in this publish",
  chipsLive = false,
  summary,
  actions,
  children,
  embedded = false,
  className,
}: PublishBarProps) {
  const stickyFooterRef = useStickyFooter();
  const scrolledTo = useRef(0);
  const uid = useId();
  const [openReasons, setOpenReasons] = useState<ReadonlySet<string>>(new Set());
  const reasonId = (platform: string) => `${uid}-reason-${platform}`;
  const withReason = chips.filter((chip) => REASON_STATES.has(chip.state) && chip.reason);

  function setReasonOpen(platform: string, open: boolean) {
    setOpenReasons((prev) => {
      const next = new Set(prev);
      if (open) next.add(platform);
      else next.delete(platform);
      return next;
    });
  }

  return (
    <section
      ref={embedded ? undefined : stickyFooterRef}
      aria-label={embedded ? "More platforms" : "Publish"}
      data-publish-bar={embedded ? "embedded" : ""}
      onFocus={embedded ? undefined : (e) => keepFocusInView(e, scrolledTo.current)}
      onScroll={
        embedded
          ? undefined
          : (e) => {
              if (e.target === e.currentTarget) scrolledTo.current = e.currentTarget.scrollTop;
            }
      }
      className={cn(
        embedded
          ? "border-t border-border"
          : cn(
              "fixed bottom-0 left-0 right-0 z-10 border-t border-border bg-paper pb-[env(safe-area-inset-bottom)] md:left-14 lg:left-[240px]",
              "max-md:z-40 max-md:border-ink",
              // Never taller than the screen (a time for each of seven posts on a phone): it scrolls inside.
              "max-h-[calc(100dvh-var(--app-header-height,0px)-1rem)] overflow-y-auto overscroll-contain",
            ),
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-4 max-md:p-4">
        {summary || chips.length > 0 ? (
          <div className="flex min-w-0 flex-col gap-2">
            {summary}
            {chips.length > 0 ? (
              <ul
                aria-label={chipsLabel}
                aria-live={chipsLive ? "polite" : undefined}
                className="flex flex-wrap items-center gap-2"
              >
                {chips.map((chip) => (
                  <li key={chip.platform} data-chip-platform={chip.platform} className="inline-flex items-center gap-1">
                    <PublishChip
                      chip={chip}
                      selected={!!selected?.has(chip.platform)}
                      locked={chipsLocked}
                      onToggle={() => onToggleChip?.(chip.platform)}
                    />
                    {chip.reason && REASON_STATES.has(chip.state) ? (
                      <DisclosureButton
                        iconOnly
                        aria-label={reasonButtonName(chip)}
                        open={openReasons.has(chip.platform)}
                        onOpenChange={(open) => setReasonOpen(chip.platform, open)}
                        controls={reasonId(chip.platform)}
                      />
                    ) : null}
                    {chip.extra}
                  </li>
                ))}
              </ul>
            ) : null}
            {withReason.map((chip) => (
              <DisclosurePanel
                key={chip.platform}
                id={reasonId(chip.platform)}
                open={openReasons.has(chip.platform)}
                className="text-[0.8125rem] text-ink"
              >
                <p>
                  <span className="font-medium">{chip.label}.</span> {chip.reason}
                  {chip.goToPost ? (
                    <>
                      {" "}
                      <button
                        type="button"
                        onClick={chip.goToPost.onClick}
                        className="text-ink underline underline-offset-4 hover:no-underline max-md:min-h-11"
                      >
                        {chip.goToPost.label}
                      </button>
                    </>
                  ) : null}
                </p>
              </DisclosurePanel>
            ))}
          </div>
        ) : null}
        {actions ? (
          <div className="ml-auto flex flex-wrap items-start justify-end gap-3 max-md:w-full max-md:[&>*]:flex-1">
            {actions}
          </div>
        ) : null}
      </div>
      {children}
    </section>
  );
}

function PublishChip({
  chip,
  selected,
  locked,
  onToggle,
}: {
  chip: PublishChipData;
  selected: boolean;
  locked: boolean;
  onToggle: () => void;
}) {
  const block = BLOCK_TEXT[chip.state];
  // Locked chips (Needs review, a run) are a record: no danger style.
  const problem = !locked && (chip.state === "not_ready" || chip.state === "waiting");
  const ticked = !block && selected;
  // A Publish now outcome: the chip is a record, never a choice.
  const outcome = chip.state === "publishing" || chip.state === "published" || chip.state === "failed";
  return (
    <button
      type="button"
      data-chip-state={chip.state}
      // A chip that cannot be chosen stays focusable (aria-disabled) so a
      // screen reader hears why; it never toggles.
      onClick={block || locked ? undefined : onToggle}
      aria-disabled={block || locked ? true : undefined}
      aria-pressed={ticked}
      aria-busy={chip.state === "checking" || undefined}
      aria-label={chipName(chip)}
      className={cn(
        "inline-flex min-h-11 items-center gap-2 rounded-none border py-1 pl-1 pr-3 text-sm md:min-h-10",
        "motion-safe:transition-colors motion-safe:duration-150",
        outcome
          ? cn(
              "cursor-default text-ink",
              chip.state === "publishing" && "border-dashed border-ink bg-paper",
              chip.state === "published" && "border-success bg-paper",
              chip.state === "failed" && "border-danger bg-danger-muted",
            )
          : block
          ? "cursor-not-allowed border-border bg-paper text-graphite"
          : problem
            ? cn("border-dashed border-danger text-ink", ticked ? "bg-danger-muted" : "bg-paper")
            : ticked
              ? "border-ink bg-highlighter font-medium text-ink"
              : "border-graphite bg-paper text-ink hover:border-ink",
        locked && !block && "cursor-not-allowed opacity-60",
      )}
    >
      {/* A video has no still: its play icon would name no platform. */}
      {chip.thumb?.kind === "image" ? (
        <MediaThumb
          kind={chip.thumb.kind}
          src={chip.thumb.src}
          alt={chip.thumb.alt}
          index={1}
          total={1}
          labelled
          size="xs"
          durationSeconds={chip.thumb.durationSeconds ?? null}
        />
      ) : (
        <span className="inline-flex size-8 shrink-0 items-center justify-center border border-border bg-white" aria-hidden="true">
          <PlatformIcon platform={chip.platform} className="size-4" color="mono" aria-hidden="true" />
        </span>
      )}
      <span data-chip-label="">{chip.label}</span>
      {chip.account ? (
        <span className="max-w-32 truncate text-xs font-normal text-graphite max-xl:hidden">{chip.account}</span>
      ) : null}
      <ChipStateIcon state={chip.state} ticked={ticked} />
      {block ? (
        <span data-chip-state-text="" className="text-left text-xs font-normal">
          {chip.stateText ?? block}
        </span>
      ) : null}
    </button>
  );
}

/** "Instagram Reel @fernhill", "LinkedIn Post, not ready", "X Post, already published". */
function chipName(chip: PublishChipData): string {
  const block = BLOCK_TEXT[chip.state];
  const name = chip.account ? `${chip.label} ${chip.account}` : chip.label;
  if (block) return `${name}, ${(chip.stateText ?? block).toLowerCase()}`;
  if (chip.state === "not_ready") return `${name}, not ready`;
  if (chip.state === "waiting") return `${name}, waiting for the video`;
  return name;
}

function ChipStateIcon({ state, ticked }: { state: PublishChipState; ticked: boolean }) {
  const className = "size-3.5 shrink-0";
  if (state === "not_ready" || state === "unknown" || state === "failed") {
    return <CircleAlert className={cn(className, "text-danger")} aria-hidden="true" />;
  }
  if (state === "skipped") return <CircleAlert className={cn(className, "text-graphite")} aria-hidden="true" />;
  if (state === "published") return <CircleCheck className={cn(className, "text-success")} aria-hidden="true" />;
  if (state === "waiting" || state === "checking" || state === "publishing") {
    return <Loader2 className={cn(className, "motion-safe:animate-spin")} aria-hidden="true" />;
  }
  if (state === "reached") return <CircleCheck className={cn(className, "text-success")} aria-hidden="true" />;
  if (state === "scheduled") return <Clock className={cn(className, "text-graphite")} aria-hidden="true" />;
  return ticked ? <Check className={className} aria-hidden="true" /> : null;
}
