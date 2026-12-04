import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

// The only place in the app that pulses. Off under reduced motion: the
// visually hidden "Loading {section}" line still says what is happening.
const BLOCK = "rounded-none bg-border motion-safe:animate-pulse";

export interface SkeletonProps {
  className?: string;
}

/** One grey block. Hidden from assistive tech: the surrounding SkeletonGroup speaks for it. */
export function Skeleton({ className }: SkeletonProps) {
  return <div className={cn("relative overflow-hidden", BLOCK, className)} aria-hidden="true" />;
}

export interface SkeletonGroupProps {
  /** Page name as it appears in its H1 and the nav, read as "Loading {label}", e.g. "Analytics". */
  label: string;
  /** Replaces "Loading {label}" when the wait is not a load, e.g. "Writing the article". */
  message?: string;
  children: ReactNode;
  /** Applies to the aria-busy container that holds the blocks. */
  className?: string;
}

/**
 * A loading placeholder: one visually hidden `role="status"` line ("Loading
 * {label}") and, beside it, the `aria-busy` container of aria-hidden blocks.
 * The line sits outside the busy container so screen readers still read it.
 */
export function SkeletonGroup({ label, message, children, className }: SkeletonGroupProps) {
  return (
    <>
      <span role="status" className="sr-only" data-skeleton-status="">
        {message ?? `Loading ${label}`}
      </span>
      <div aria-busy="true" data-skeleton-group="" className={className}>
        {children}
      </div>
    </>
  );
}

// Widths cycle so lines read as text, not bars; the last line is short.
const LINE_WIDTHS = ["w-full", "w-11/12", "w-4/5", "w-10/12"];

export interface SkeletonTextProps {
  /** Number of lines. Default 3. */
  lines?: number;
  className?: string;
}

/** A paragraph: n lines of body-text height. */
export function SkeletonText({ lines = 3, className }: SkeletonTextProps) {
  // NaN, zero, negatives and fractions all become a whole number of at least one line.
  const count = Number.isFinite(lines) ? Math.max(1, Math.floor(lines)) : 1;
  return (
    <div className={cn("space-y-2", className)} aria-hidden="true" data-skeleton="text">
      {Array.from({ length: count }, (_, i) => (
        <div
          key={i}
          className={cn(
            "h-3",
            BLOCK,
            count > 1 && i === count - 1 ? "w-3/5" : LINE_WIDTHS[i % LINE_WIDTHS.length]
          )}
        />
      ))}
    </div>
  );
}

export interface SkeletonRowProps {
  /** Leading square thumbnail, as in Content rows. Default true. */
  thumbnail?: boolean;
  /** Trailing short block for a status or date. Default true. */
  trailing?: boolean;
  className?: string;
}

/** A list row: thumbnail plus two lines (title and meta), for Content and Blog lists. */
export function SkeletonRow({ thumbnail = true, trailing = true, className }: SkeletonRowProps) {
  return (
    <div
      className={cn("flex items-center gap-4 border-b border-border px-6 py-4", className)}
      aria-hidden="true"
      data-skeleton="row"
    >
      {thumbnail && <div className={cn("size-12 shrink-0", BLOCK)} />}
      <div className="min-w-0 flex-1 space-y-2">
        <div className={cn("h-4 w-3/5", BLOCK)} />
        <div className={cn("h-3 w-1/4", BLOCK)} />
      </div>
      {trailing && <div className={cn("h-5 w-20 shrink-0", BLOCK)} />}
    </div>
  );
}

export interface SkeletonCardProps {
  /** Body lines under the title. Default 2. */
  lines?: number;
  /** Media block above the title, 1200:630. */
  media?: boolean;
  className?: string;
}

/** A Card's outline (white, 1px border) with a title and body lines. */
export function SkeletonCard({ lines = 2, media = false, className }: SkeletonCardProps) {
  return (
    <div
      className={cn("rounded-none border border-border bg-white p-6", className)}
      aria-hidden="true"
      data-skeleton="card"
    >
      {media && <div className={cn("mb-4 aspect-[1200/630] w-full", BLOCK)} />}
      <div className={cn("mb-3 h-4 w-2/5", BLOCK)} />
      {lines > 0 && <SkeletonText lines={lines} />}
    </div>
  );
}

export interface SkeletonHeaderProps {
  /** Short block above the title, where a back link sits. */
  back?: boolean;
  /** Line under the title. Default true. */
  subtitle?: boolean;
  /** Button-sized block on the right. */
  action?: boolean;
  className?: string;
}

/** The PageHeader's outline while a section loads. No heading: the page's H1 arrives with the page. */
export function SkeletonHeader({ back = false, subtitle = true, action = false, className }: SkeletonHeaderProps) {
  return (
    <div
      className={cn("mb-8 flex flex-col gap-4 md:flex-row md:items-start md:justify-between", className)}
      aria-hidden="true"
      data-skeleton="header"
    >
      <div className="min-w-0 flex-1">
        {back && <div className={cn("mb-4 h-4 w-28", BLOCK)} />}
        <div className={cn("h-10 w-64 max-w-full", BLOCK)} />
        {subtitle && <div className={cn("mt-3 h-3.5 w-80 max-w-full", BLOCK)} />}
      </div>
      {action && <div className={cn("h-11 w-40 shrink-0", BLOCK)} />}
    </div>
  );
}
