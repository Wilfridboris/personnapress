"use client";

import { useId, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import type { PostFormat } from "@/lib/types";

export const FORMAT_LABELS: Record<PostFormat, string> = {
  feed: "Feed",
  poll: "Poll",
  thread: "Thread",
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
  document: "Document",
  reel: "Reel",
  video: "Video",
};

interface FormatSelectorProps {
  platform: string;
  /** Spoken platform name for the radiogroup label, e.g. "Facebook". Defaults to `platform`. */
  platformLabel?: string;
  value: PostFormat;
  availableFormats: PostFormat[];
  locked: boolean;
  disabled?: boolean;
  /**
   * True while this platform's post is publishing: the server refuses a format
   * change until it finishes, so the choice is disabled with a hint saying why.
   */
  publishing?: boolean;
  /**
   * Formats the platform can publish today (Story 28.2). Any other available
   * format shows "Publishing soon". When omitted, every format is publishable.
   */
  publishableFormats?: PostFormat[];
  onSelect: (format: PostFormat) => void;
}

/**
 * Paper-Style radiogroup for per-platform Post Format selection (Story 27.6).
 * Renders only when more than one format is available; disabled when the
 * platform's post is already published (locked), while it is publishing, or
 * while a change is pending. Arrow keys move focus only; Enter, Space or a
 * click chooses, so passing over a format never saves it or starts a draft.
 */
export function FormatSelector({
  platform,
  platformLabel,
  value,
  availableFormats,
  locked,
  disabled = false,
  publishing = false,
  publishableFormats,
  onSelect,
}: FormatSelectorProps) {
  const radioRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const uid = useId();

  // Roving tabindex anchor: the selected radio is the single tab stop, or the
  // first radio when none is selected (WCAG radiogroup pattern).
  const selectedIndex = availableFormats.indexOf(value);
  const activeIndex = selectedIndex >= 0 ? selectedIndex : 0;

  // The format holding the tab stop. Arrows and focus move it without
  // choosing; it returns to the saved format whenever the saved value changes
  // or focus leaves the group. Tracked by format, not index, so a changed
  // format list never moves it onto a different format.
  const [focusFormat, setFocusFormat] = useState<PostFormat>(value);
  const [prevValue, setPrevValue] = useState(value);
  if (prevValue !== value) {
    setPrevValue(value);
    setFocusFormat(value);
  }

  if (availableFormats.length <= 1) return null;

  const isDisabled = locked || publishing || disabled;
  const focusFormatIndex = availableFormats.indexOf(focusFormat);
  const tabStopIndex = focusFormatIndex >= 0 ? focusFormatIndex : activeIndex;

  const instructionId = `${uid}-instruction`;
  const lockedHintId = `${uid}-locked`;
  const publishingHintId = `${uid}-publishing`;
  const hintId = locked ? lockedHintId : publishing ? publishingHintId : null;
  const describedBy =
    [isDisabled ? null : instructionId, hintId].filter(Boolean).join(" ") || undefined;

  // ArrowLeft/ArrowUp -> previous, ArrowRight/ArrowDown -> next, wrapping at
  // the ends. Focus moves only; Enter, Space or a click chooses the format.
  function moveTo(nextIndex: number) {
    const count = availableFormats.length;
    const wrapped = ((nextIndex % count) + count) % count;
    setFocusFormat(availableFormats[wrapped]);
    radioRefs.current[wrapped]?.focus();
  }

  return (
    <div className="mb-3">
      <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-2">
        Post format
      </p>
      <div
        role="radiogroup"
        aria-label={`Post format for ${platformLabel ?? platform}`}
        aria-describedby={describedBy}
        className="flex flex-wrap gap-2"
        onBlur={(e) => {
          // Leaving the group puts the tab stop back on the saved format.
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            setFocusFormat(value);
          }
        }}
      >
        {availableFormats.map((format, index) => {
          const isSelected = value === format;
          const publishingSoon =
            publishableFormats !== undefined && !publishableFormats.includes(format);
          const soonId = `${uid}-${format}-soon`;
          return (
            <button
              key={format}
              ref={(el) => {
                radioRefs.current[index] = el;
              }}
              type="button"
              role="radio"
              aria-checked={isSelected}
              aria-label={FORMAT_LABELS[format]}
              aria-describedby={publishingSoon ? soonId : undefined}
              disabled={isDisabled}
              tabIndex={index === tabStopIndex ? 0 : -1}
              onFocus={() => setFocusFormat(format)}
              onClick={() => !isDisabled && onSelect(format)}
              onKeyDown={(e) => {
                if (isDisabled) return;
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelect(format);
                  return;
                }
                if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
                  e.preventDefault();
                  moveTo(index - 1);
                  return;
                }
                if (e.key === "ArrowRight" || e.key === "ArrowDown") {
                  e.preventDefault();
                  moveTo(index + 1);
                }
              }}
              className={cn(
                "flex-1 flex flex-col items-center justify-center text-center min-h-[44px] px-3 py-2 border text-sm font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                isSelected
                  ? "bg-[#FFF1B8] border-[#111111] text-ink shadow-[4px_4px_0px_#111111]"
                  : "bg-white border-[#E5E5E5] text-graphite",
                isDisabled && "opacity-60 cursor-not-allowed"
              )}
            >
              <span>{FORMAT_LABELS[format]}</span>
              {publishingSoon && (
                <span id={soonId} className="text-[11px] font-normal text-graphite">
                  Publishing soon
                </span>
              )}
            </button>
          );
        })}
      </div>
      {!isDisabled && (
        <p id={instructionId} className="sr-only">
          Use the arrow keys to move between formats, then press Enter or Space to choose.
        </p>
      )}
      {locked ? (
        <p id={lockedHintId} className="text-[12px] text-graphite mt-1">
          Format cannot change after publishing.
        </p>
      ) : publishing ? (
        <p id={publishingHintId} className="text-[12px] text-graphite mt-1">
          Format can&apos;t change while this post is publishing.
        </p>
      ) : null}
    </div>
  );
}
