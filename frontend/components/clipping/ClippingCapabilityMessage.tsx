"use client";

import { useEffect, useId, useRef } from "react";
import { MonitorX, RefreshCw } from "lucide-react";
import { CLIPPING_REQUIREMENT, type ClippingSupport } from "@/lib/clipping/capabilities";

type UnsupportedSupport = Extract<ClippingSupport, { status: "unsupported" }>;

interface ClippingCapabilityMessageProps {
  support: UnsupportedSupport;
  /** Runs the browser check again (for example after switching device mode). */
  onRetry?: () => void;
  /** Move focus to the heading when shown (after "Check again"). */
  focusOnMount?: boolean;
}

const TITLES: Record<UnsupportedSupport["reason"], string> = {
  mobile_device: "The clip editor needs a computer",
  no_webcodecs: "This browser cannot edit video",
  no_worker: "This browser cannot edit video",
  no_video_decode: "This browser cannot read this kind of video",
  no_audio_decode: "This browser cannot read recording audio",
  check_failed: "This browser could not be checked",
};

/**
 * Shown in place of the clip editor when the browser or device lacks a
 * required capability (Story 31.1, D-5). Names what is needed in plain words.
 */
export function ClippingCapabilityMessage({
  support,
  onRetry,
  focusOnMount = false,
}: ClippingCapabilityMessageProps) {
  const titleId = useId();
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (focusOnMount) headingRef.current?.focus();
  }, [focusOnMount]);

  return (
    <section
      aria-labelledby={titleId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 sm:p-8 shadow-[4px_4px_0px_#111111]"
    >
      <div className="flex items-start gap-4">
        <MonitorX className="size-6 shrink-0 text-ink mt-0.5" aria-hidden="true" />
        <div className="min-w-0">
          <h2
            id={titleId}
            ref={headingRef}
            tabIndex={-1}
            className="text-xl font-semibold tracking-tight text-ink text-balance focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            {TITLES[support.reason]}
          </h2>
          <p className="mt-3 text-sm text-graphite text-pretty">{support.message}</p>
          <p className="mt-4 text-sm text-ink">
            <span className="font-medium">What you need: </span>
            {CLIPPING_REQUIREMENT}, on a laptop or desktop computer.
          </p>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="mt-6 inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-paper px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            >
              <RefreshCw className="size-4" aria-hidden="true" />
              Check again
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
