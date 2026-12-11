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
      <div className="min-w-0 flex-1">
        <h3 id={headingId} className="font-body text-base font-semibold leading-tight text-ink">
          {name}
        </h3>
        {account ? <p className="truncate text-sm text-graphite">{account}</p> : null}
      </div>
      <StatusBadge domain="post" status={status.key} detail={status.detail} />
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
