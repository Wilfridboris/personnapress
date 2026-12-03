import { clsx } from "clsx";
import { Loader2, TriangleAlert } from "lucide-react";
import { statusEntry } from "@/lib/status";
import type { StatusDomain, StatusFamily } from "@/lib/status";

export interface StatusBadgeProps {
  domain: StatusDomain;
  /** Display key from lib/status.ts, e.g. "needs_review". */
  status: string;
  size?: "sm" | "md";
  /** Rendered after the label, e.g. "Thu 18 Jun, 9:00 AM" for Scheduled. */
  detail?: string;
  className?: string;
}

const FAMILY_CLASSES: Record<StatusFamily, string> = {
  act: "bg-highlighter border-solid border-ink text-ink",
  moving: "bg-paper border-dashed border-ink text-ink",
  waiting: "bg-white border-solid border-ink text-ink",
  done: "bg-success border-solid border-transparent text-white",
  problem: "bg-danger border-solid border-transparent text-white",
  closed: "bg-transparent border-solid border-border text-graphite",
  partly: "bg-white border-solid border-danger text-danger",
};

const SIZE_CLASSES = {
  sm: "h-[22px]",
  md: "h-[26px]",
} as const;

/**
 * One status badge (UX kit 4.2). The label always carries the meaning; colour
 * and icon only reinforce it. A plain span, never a live region.
 */
export function StatusBadge({ domain, status, size = "sm", detail, className }: StatusBadgeProps) {
  const entry = statusEntry(domain, status);
  if (!entry) return null;

  const { family } = entry;
  const Icon = family === "moving" ? Loader2 : family === "partly" ? TriangleAlert : entry.icon;
  const struck = family === "closed" && !entry.plain;

  return (
    <span
      data-family={family}
      className={clsx(
        "inline-flex shrink-0 items-center gap-1 whitespace-nowrap",
        "border px-2 rounded-[2px]",
        "font-body text-label",
        SIZE_CLASSES[size],
        FAMILY_CLASSES[family],
        className,
      )}
    >
      {Icon && (
        <Icon
          className={clsx("size-3 shrink-0", family === "moving" && "motion-safe:animate-spin")}
          aria-hidden="true"
        />
      )}
      <span className={clsx(struck && "line-through")}>{entry.label}</span>
      {detail && <span>, {detail}</span>}
    </span>
  );
}
