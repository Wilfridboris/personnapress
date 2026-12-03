"use client";

import { useState, useRef, useEffect, useId, useCallback } from "react";
import Link from "next/link";
import { Info } from "lucide-react";
import { useClientStore } from "@/lib/stores/useClientStore";

type UnavailabilityReason =
  | "page_under_100_likes"
  | "permission_missing"
  | "no_snapshot"
  | "scope_missing"
  | "member_post_unsupported"
  | "member_metrics_disabled"
  | "member_scope_missing"
  | "consent_revoked"
  | "no_data_yet"
  | "token_expired"
  | "unknown"
  | string
  | null;

interface Props {
  reason: UnavailabilityReason;
}

const REASON_COPY: Record<string, string> = {
  page_under_100_likes:
    "Facebook only provides post insights for Pages with 100+ likes. Analytics will appear here once this Page reaches that threshold.",
  permission_missing:
    "Analytics permissions have not been granted for this platform. Reconnect the platform and enable insights permissions to start tracking.",
  // LinkedIn reason codes (Story 25.1 org path + Story 25.2 member path) — keys must exactly
  // match backend unavailable_reason strings from linkedin_metrics.py (AC #9a). Do not rename
  // without updating both sides.
  scope_missing:
    "LinkedIn analytics permissions are missing. Reconnect your LinkedIn account and grant analytics access.",
  member_post_unsupported:
    "Analytics for LinkedIn personal posts are not yet available. Company page analytics are fully supported.",
  member_metrics_disabled:
    "Personal LinkedIn post analytics are not enabled yet. They will appear here once the feature is turned on.",
  member_scope_missing:
    "Personal LinkedIn post analytics need an updated permission. Reconnect LinkedIn to grant analytics access.",
  consent_revoked:
    "LinkedIn analytics access was revoked for this account. Reconnect LinkedIn to resume personal post analytics.",
  no_data_yet:
    "LinkedIn analytics data is not yet available. Stats usually appear within a few hours of publishing.",
  token_expired:
    "Your LinkedIn connection has expired. Reconnect your account to resume analytics collection.",
  unknown:
    "LinkedIn analytics are temporarily unavailable. Data will resume collecting on the next check.",
};

// Reasons a user can fix by reconnecting LinkedIn — these surface a reconnect link inside the
// tooltip (AC #7). The link opens the active client's Connections page; with no active client
// there is no link.
const RECONNECT_REASONS = new Set<string>([
  "scope_missing",
  "member_scope_missing",
  "consent_revoked",
  "token_expired",
]);

const GENERIC_COPY = "Analytics not available for this platform.";

function getTooltipCopy(reason: UnavailabilityReason): string | null {
  if (!reason) return null;
  return REASON_COPY[reason] ?? null;
}

export function PlatformUnavailableState({ reason }: Props) {
  const [open, setOpen] = useState(false);
  const tooltipId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const tooltipCopy = getTooltipCopy(reason);
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const showReconnect =
    isInitialized && !!activeClientId && typeof reason === "string" && RECONNECT_REASONS.has(reason);

  const close = useCallback(() => setOpen(false), []);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") close();
    }
    function onMouseDown(e: MouseEvent) {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        close();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onMouseDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onMouseDown);
    };
  }, [open, close]);

  return (
    <span className="relative inline-flex items-center gap-1.5 text-xs text-graphite font-mono">
      <span aria-label="Analytics not available">{GENERIC_COPY}</span>
      {tooltipCopy && (
        <span ref={wrapperRef} className="relative">
          <button
            ref={buttonRef}
            type="button"
            aria-label="Why is analytics unavailable?"
            aria-expanded={open}
            aria-controls={tooltipId}
            onClick={() => setOpen((v) => !v)}
            className="inline-flex items-center justify-center w-4 h-4 rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
          >
            <Info className="size-3.5 text-graphite" aria-hidden="true" />
          </button>
          {open && (
            <span
              id={tooltipId}
              className="absolute z-50 bottom-full left-1/2 -translate-x-1/2 mb-2 w-64 bg-ink text-paper text-xs font-mono p-2 shadow-brutal-sm"
            >
              {tooltipCopy}
              {showReconnect && (
                <Link
                  href={`/clients/${activeClientId}/connections`}
                  className="mt-1.5 inline-flex min-h-11 items-center gap-1 text-paper underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-paper"
                >
                  Reconnect LinkedIn in Connections
                </Link>
              )}
              <span className="absolute top-full left-1/2 -translate-x-1/2 w-0 h-0 border-l-4 border-r-4 border-t-4 border-l-transparent border-r-transparent border-t-ink" />
            </span>
          )}
        </span>
      )}
    </span>
  );
}
