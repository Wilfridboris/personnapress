"use client";

import { MinusCircle } from "lucide-react";
import { Menu } from "@/components/ui/Menu";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { StatusBadge } from "@/components/ui/StatusBadge";
import type { DisplayStatus } from "@/lib/status";

export interface DestinationCardHeaderProps {
  platform: string;
  /** The platform name, also the card's accessible name. */
  name: string;
  /** Id of the heading, so the card section is labelled by it. */
  headingId: string;
  /** The account the post goes out as, in graphite; hidden when unknown. */
  account?: string | null;
  status: DisplayStatus;
  /** Shows the overflow menu with "Remove from Campaign". */
  onRemove?: () => void;
  /** Why Remove cannot run now (a save in progress). */
  removeDisabledReason?: string;
}

/**
 * Kit 6.3 card header: platform mark, name, account line, the post status and
 * a quiet overflow menu holding "Remove from Campaign".
 */
export function DestinationCardHeader({
  platform,
  name,
  headingId,
  account,
  status,
  onRemove,
  removeDisabledReason,
}: DestinationCardHeaderProps) {
  return (
    <div className="flex items-center gap-3 px-4 py-3 min-h-14">
      <PlatformIcon platform={platform} className="size-4 shrink-0" color="mono" />
      {/* On a phone the badge goes under the name, so a long one never pushes the name away. */}
      <div className="flex min-w-0 flex-1 flex-col items-start gap-1.5 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
        <div className="min-w-0 max-w-full">
          {/* Focusable from code: the place to go on when an answered alert leaves the card. */}
          <h3 id={headingId} tabIndex={-1} className="font-body text-base font-semibold leading-tight text-ink">
            {name}
          </h3>
          {account ? <p className="truncate text-sm text-graphite">{account}</p> : null}
        </div>
        <StatusBadge
          domain="post"
          status={status.key}
          detail={status.detail}
          className="max-sm:h-auto max-sm:min-h-[22px] max-sm:max-w-full max-sm:whitespace-normal max-sm:py-0.5"
        />
      </div>
      {onRemove ? (
        <Menu
          label={`Options for the ${name} post`}
          items={[
            {
              id: "remove",
              label: "Remove from Campaign",
              icon: MinusCircle,
              onSelect: onRemove,
              disabledReason: removeDisabledReason,
            },
          ]}
        />
      ) : null}
    </div>
  );
}
