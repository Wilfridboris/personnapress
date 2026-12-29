"use client";

import { useId, type ReactNode, type RefObject } from "react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { cn } from "@/lib/utils";
import type { ConnectionDisplayStatus } from "@/lib/connectionCard";

/**
 * The one connection card pattern (s32, kit 4.6 and 2.7): platform icon, where
 * it posts, the connection status, a few plain lines, one primary action and a
 * quiet "Disconnect". Inline forms and pickers open inside the same card as
 * `children`.
 */
export interface ConnectionCardShellProps {
  platform: string;
  /** Glossary platform name, used in the Disconnect label. */
  label: string;
  /** "LinkedIn, FastiAds page", or the platform name alone. */
  title: string;
  status: ConnectionDisplayStatus;
  /** Shown beside the status, e.g. a "Beta" mark. */
  badge?: ReactNode;
  /** Plain lines under the title: reason, posting target, notes. */
  details?: ReactNode;
  /** The one primary action: Connect, Reconnect {Platform} or a setup action. */
  primaryAction?: ReactNode;
  /** Opens the Disconnect dialog; omit when not connected. */
  onDisconnect?: () => void;
  disconnectRef?: RefObject<HTMLButtonElement | null>;
  /** The card's heading, to bring the card into view and to give it the focus. */
  titleRef?: RefObject<HTMLHeadingElement | null>;
  children?: ReactNode;
}

export function ConnectionCardShell({
  platform,
  label,
  title,
  status,
  badge,
  details,
  primaryAction,
  onDisconnect,
  disconnectRef,
  titleRef,
  children,
}: ConnectionCardShellProps) {
  const titleId = useId();
  const connected = status !== "not_connected";
  const hasActions = !!primaryAction || !!onDisconnect;

  return (
    <Card
      as="article"
      aria-labelledby={titleId}
      data-connection-status={status}
      className={cn("md:p-5", connected && "border-ink")}
    >
      <div className="flex items-start justify-between gap-4 max-md:flex-col max-md:items-stretch">
        <div className="flex min-w-0 items-start gap-3">
          <PlatformIcon
            platform={platform}
            className="mt-0.5 size-5 shrink-0"
            color={connected ? "brand" : "mono"}
          />
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              {/* h2: the cards sit directly under the page H1 (or the Client page tabs). */}
              <h2
                id={titleId}
                ref={titleRef}
                tabIndex={titleRef ? -1 : undefined}
                className="min-w-0 text-base font-semibold leading-snug text-ink [overflow-wrap:anywhere] focus-visible:outline-none!"
              >
                {title}
              </h2>
              <StatusBadge domain="connection" status={status} />
              {badge}
            </div>
            {details && <div className="space-y-1 text-sm text-graphite">{details}</div>}
          </div>
        </div>

        {hasActions && (
          <div className="flex shrink-0 items-center gap-3 max-md:w-full max-md:flex-col max-md:items-stretch">
            {primaryAction}
            {onDisconnect && (
              <Button
                ref={disconnectRef}
                variant="quiet"
                size="sm"
                onClick={onDisconnect}
                aria-label={`Disconnect ${label}`}
                className="text-graphite hover:text-ink max-md:justify-center"
              >
                Disconnect
              </Button>
            )}
          </div>
        )}
      </div>

      {children}
    </Card>
  );
}

type LinkVariant = "primary" | "secondary";

const linkVariantClasses: Record<LinkVariant, string> = {
  primary: "bg-ink text-white border-ink shadow-brutal hover:bg-white hover:text-ink",
  secondary: "bg-transparent text-ink border-ink hover:bg-ink hover:text-white",
};

/**
 * A sign-in link styled as the kit Button (sm). A plain anchor, not a Next
 * Link: the OAuth start routes set a state cookie, so they must never be
 * prefetched or soft-navigated.
 */
export function OAuthLinkButton({
  href,
  children,
  variant = "secondary",
  "aria-label": ariaLabel,
  onClick,
}: {
  href: string;
  children: ReactNode;
  variant?: LinkVariant;
  "aria-label"?: string;
  onClick?: () => void;
}) {
  return (
    <a
      href={href}
      onClick={onClick}
      aria-label={ariaLabel}
      className={cn(
        "relative inline-flex items-center justify-center gap-2 rounded-none border font-medium",
        // 44px at every size: a sign-in is the card's main action.
        "min-h-11 max-md:min-h-[44px] px-3 py-1 text-xs whitespace-nowrap",
        "transition-all duration-150 max-md:w-full",
        // The kit focus style: 2px ink outline, 2px offset.
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
        linkVariantClasses[variant],
      )}
    >
      {children}
    </a>
  );
}
