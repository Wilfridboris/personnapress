"use client";

import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";

interface SlideViewerProps {
  /** Accessible name of the whole viewer, e.g. "Instagram Carousel preview". */
  label: string;
  /** What one slide is called in the position text, e.g. "Image" or "Page". */
  itemNoun: string;
  count: number;
  renderSlide: (index: number) => ReactNode;
  className?: string;
}

const navButton =
  "inline-flex items-center justify-center gap-1.5 min-h-[44px] min-w-[44px] px-3 border border-ink bg-white text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 aria-disabled:opacity-40 aria-disabled:cursor-not-allowed aria-disabled:hover:bg-white aria-disabled:hover:text-ink";

/**
 * One-slide-at-a-time viewer for the Approval Gate previews (Story 28.11).
 *
 * Previous and Next buttons with accessible names, ArrowLeft, ArrowRight,
 * Home, and End while focus is on the viewer or inside it (the viewer itself
 * takes focus when it has more than one slide), and the position announced
 * through a polite live region. It never advances on its own and has no
 * slide animation, so reduced-motion users see the same instant change.
 * Only one slide is in the layout at a time, so it never scrolls sideways.
 */
export function SlideViewer({ label, itemNoun, count, renderSlide, className }: SlideViewerProps) {
  const hintId = useId();
  const [index, setIndex] = useState(0);
  if (count <= 0) return null;
  // The selection can shrink under the viewer (an image removed): stay in range.
  const current = Math.min(index, count - 1);
  const go = (next: number) => setIndex(Math.max(0, Math.min(count - 1, next)));

  function handleKeyDown(e: KeyboardEvent<HTMLElement>) {
    // Leave keys alone inside text fields, should a slide ever hold one.
    const target = e.target as HTMLElement;
    if (target.closest("input, textarea, select, [contenteditable='true']")) return;
    let next: number | null = null;
    if (e.key === "ArrowLeft") next = current - 1;
    else if (e.key === "ArrowRight") next = current + 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = count - 1;
    if (next === null) return;
    e.preventDefault();
    go(next);
  }

  const position = `${itemNoun} ${current + 1} of ${count}`;

  return (
    <section
      aria-roledescription="carousel"
      aria-label={label}
      aria-describedby={count > 1 ? hintId : undefined}
      tabIndex={count > 1 ? 0 : undefined}
      onKeyDown={handleKeyDown}
      className={cn(
        "min-w-0 space-y-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
        className,
      )}
      data-slide-viewer=""
    >
      <div
        role="group"
        aria-roledescription="slide"
        aria-label={position}
        className="min-w-0"
      >
        {renderSlide(current)}
      </div>
      {count > 1 && (
        <div className="flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => go(current - 1)}
            // aria-disabled, not disabled: focus stays on the button at the ends.
            aria-disabled={current === 0 || undefined}
            aria-label={`Previous ${itemNoun.toLowerCase()}`}
            className={navButton}
          >
            <ChevronLeft className="size-4" aria-hidden="true" />
            <span className="max-sm:sr-only">Previous</span>
          </button>
          <p
            className="text-xs font-mono text-graphite text-center"
            aria-live="polite"
            aria-atomic="true"
            data-testid="slide-position"
          >
            {position}
          </p>
          <button
            type="button"
            onClick={() => go(current + 1)}
            aria-disabled={current === count - 1 || undefined}
            aria-label={`Next ${itemNoun.toLowerCase()}`}
            className={navButton}
          >
            <span className="max-sm:sr-only">Next</span>
            <ChevronRight className="size-4" aria-hidden="true" />
          </button>
        </div>
      )}
      {count > 1 && (
        <p id={hintId} className="sr-only">
          Use the left and right arrow keys to move between slides.
        </p>
      )}
    </section>
  );
}
