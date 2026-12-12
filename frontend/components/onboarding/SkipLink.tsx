"use client";

import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface Props {
  onClick: () => void;
  children: ReactNode;
  /** Working: the action stays focusable (aria-disabled) but ignores clicks. */
  busy?: boolean;
}

/** A quiet text action for "Skip this step" and "Finish later". */
export function SkipLink({ onClick, children, busy = false }: Props) {
  return (
    <button
      type="button"
      onClick={() => {
        if (!busy) onClick();
      }}
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      className={cn(
        "inline-flex min-h-11 items-center px-1 font-body text-sm text-graphite underline underline-offset-2 md:min-h-8",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
        busy ? "cursor-wait opacity-60" : "hover:text-ink"
      )}
    >
      {children}
    </button>
  );
}
