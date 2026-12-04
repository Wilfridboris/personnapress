"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
import { LayoutDashboard, RotateCcw } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "./Button";

/** The props Next 16.2 passes to a segment's `error.tsx`. */
export interface SegmentErrorProps {
  error: Error & { digest?: string };
  unstable_retry: () => void;
}

export interface ErrorStateProps {
  /** Calls the segment's `unstable_retry`: re-fetches and re-renders it. */
  onRetry: () => void;
  /**
   * One plain line saying what went wrong, when known. Never the error's own
   * message or a stack trace. Defaults to an offline line when the browser is offline.
   */
  description?: string;
  /** Logged to the console for debugging; never rendered. */
  error?: Error & { digest?: string };
  /**
   * The way out next to "Try again". Defaults to "Go to Dashboard". Pass null
   * where that link would reload the failing route (the Dashboard's own error screen).
   */
  escape?: ErrorStateEscape | null;
  className?: string;
}

export interface ErrorStateEscape {
  href: string;
  /** "Go to Dashboard" */
  label: string;
}

const DASHBOARD_ESCAPE: ErrorStateEscape = { href: "/dashboard", label: "Go to Dashboard" };

function subscribeOnline(onChange: () => void) {
  window.addEventListener("online", onChange);
  window.addEventListener("offline", onChange);
  return () => {
    window.removeEventListener("online", onChange);
    window.removeEventListener("offline", onChange);
  };
}

function isOffline() {
  return navigator.onLine === false;
}

const OFFLINE_LINE = "You are offline. Check your connection, then try again.";

/**
 * What a section's `error.tsx` shows when its render throws (Kit 4.9). The
 * page's own header did not render, so the title is an H2 under the app frame.
 */
export function ErrorState({
  onRetry,
  description,
  error,
  escape = DASHBOARD_ESCAPE,
  className,
}: ErrorStateProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  // The server has no navigator: it renders online, and hydration starts from that.
  const offline = useSyncExternalStore(subscribeOnline, isOffline, () => false);

  useEffect(() => {
    if (error) console.error(error);
  }, [error]);

  // The page's header never rendered, so there is no H1 to land on: focus the
  // H2 so screen readers read what happened and keyboard users start here.
  useEffect(() => {
    headingRef.current?.focus();
  }, []);

  const line = description ?? (offline ? OFFLINE_LINE : undefined);

  return (
    <div
      data-error-state=""
      className={cn("flex flex-col items-start border border-danger bg-white p-8 max-md:p-6", className)}
    >
      <h2 ref={headingRef} tabIndex={-1} className="font-display text-2xl font-bold leading-tight text-ink">
        This page did not load.
      </h2>
      {line && <p className="mt-2 max-w-md text-sm text-graphite text-pretty">{line}</p>}
      <div className="mt-6 flex flex-wrap items-center gap-3">
        <Button variant="primary" iconStart={RotateCcw} onClick={() => onRetry()}>
          Try again
        </Button>
        {escape && (
          <Button
            variant="secondary"
            href={escape.href}
            iconStart={escape.href === DASHBOARD_ESCAPE.href ? LayoutDashboard : undefined}
          >
            {escape.label}
          </Button>
        )}
      </div>
    </div>
  );
}

export interface SectionErrorProps extends SegmentErrorProps {
  /** See ErrorState: null hides the way out, for the Dashboard's own error screen. */
  escape?: ErrorStateEscape | null;
}

/**
 * The body of every section `error.tsx`: ErrorState wired to the segment's
 * `unstable_retry`, so "Try again" re-fetches and re-renders that segment.
 */
export function SectionError({ error, unstable_retry, escape }: SectionErrorProps) {
  return <ErrorState error={error} onRetry={unstable_retry} escape={escape} />;
}
