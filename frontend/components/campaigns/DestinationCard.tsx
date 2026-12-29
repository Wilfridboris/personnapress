"use client";

import { useId, type ReactNode } from "react";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, type CardTone } from "@/components/ui/Card";
import { DestinationCardFormat } from "@/components/campaigns/DestinationCardFormat";
import { DestinationCardHeader } from "@/components/campaigns/DestinationCardHeader";
import {
  DESTINATION_NAMES,
  formatLockReason,
  sectionKeyFor,
  type DestinationPlatform,
} from "@/lib/destinationCard";
import { statusEntry, type DisplayStatus } from "@/lib/status";
import type { CampaignPostFormatState, PostFormat } from "@/lib/types";

export interface DestinationCardProps {
  platform: DestinationPlatform;
  /** The platform's post-format state; absent while it loads or when it failed to load. */
  formatState?: CampaignPostFormatState;
  /** The account the post goes out as. */
  account?: string | null;
  /** The post status, from postDisplayStatus. */
  status: DisplayStatus;
  /** The Campaign cannot change now (not in review or editing). */
  readOnly: boolean;
  /** A video chosen for this post is still uploading or processing. */
  videoProcessing?: boolean;
  /** Nobody knows whether the post went out: its format waits for the answer. */
  resultUnknown?: boolean;
  /** A format change is saving. */
  formatSaving?: boolean;
  /** An Add or Remove of this platform is saving. */
  inclusionSaving?: boolean;
  /**
   * Why Add and Remove cannot run now: an Add or Remove of any platform is
   * saving ("Removing Instagram."). Undefined when none is.
   */
  inclusionBusyReason?: string;
  onSelectFormat: (format: PostFormat) => void;
  onSetIncluded: (included: boolean) => void;
  /** The card body: media, post text and previews. */
  children?: ReactNode;
  /**
   * The card's foot (s22): the ready line, or what the post is doing now. It
   * sits under a 1px rule inside a polite status region, so a change is read
   * out. Shown only while the post is in the Campaign.
   */
  footer?: ReactNode;
  /**
   * An alert at the top of the card body (s23): a failed post's reason with
   * its Retry, or the question whether a post with no answer is live. The
   * question also shows on a platform removed from the Campaign.
   */
  alert?: ReactNode;
}

function toneFor(status: DisplayStatus): CardTone {
  if (status.key === "failed") return "problem";
  return statusEntry("post", status.key)?.family === "moving" ? "moving" : "default";
}

/**
 * Kit 6.3 destination card: one per connected social platform, always on the
 * page. Header, format choice with its hint, then the body. A platform removed
 * from the Campaign collapses to its header and "Add {Platform}".
 */
export function DestinationCard({
  platform,
  formatState,
  account,
  status,
  readOnly,
  videoProcessing = false,
  resultUnknown = false,
  formatSaving = false,
  inclusionSaving = false,
  inclusionBusyReason,
  onSelectFormat,
  onSetIncluded,
  children,
  footer,
  alert,
}: DestinationCardProps) {
  const headingId = useId();
  const name = DESTINATION_NAMES[platform];
  const sectionKey = sectionKeyFor(platform);
  const included = formatState?.included !== false;
  const published = formatState?.locked === true || status.key === "published";
  const publishing = formatState?.publish_activity?.in_flight === true || status.key === "publishing";
  const editable = !readOnly && !published;
  const canChangeInclusion = editable && !publishing && !!formatState;

  return (
    <Card
      as="section"
      id={`post-${sectionKey}`}
      data-social-section={sectionKey}
      aria-labelledby={headingId}
      tone={included ? toneFor(status) : "default"}
      padding="sm"
      className="scroll-mt-24 p-0"
    >
      <DestinationCardHeader
        platform={platform}
        name={name}
        headingId={headingId}
        account={account}
        status={status}
        onRemove={included && canChangeInclusion ? () => onSetIncluded(false) : undefined}
        removeDisabledReason={inclusionBusyReason}
      />
      {included ? (
        <div className="space-y-6 border-t border-border p-4">
          {alert}
          {formatState ? (
            <DestinationCardFormat
              platformName={name}
              value={formatState.post_format}
              formats={formatState.publishable_formats ?? formatState.available_formats}
              formatLimits={formatState.format_limits}
              lockReason={formatLockReason({ published, publishing, videoProcessing, resultUnknown })}
              saving={formatSaving}
              readOnly={!editable}
              onSelect={onSelectFormat}
            />
          ) : null}
          {children}
        </div>
      ) : null}
      {included && footer ? (
        <div role="status" aria-live="polite" className="border-t border-border px-4 py-3 text-[0.8125rem] leading-normal">
          {footer}
        </div>
      ) : null}
      {!included && alert ? <div className="border-t border-border p-4">{alert}</div> : null}
      {included ? null : (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-3">
          <p className="text-sm text-graphite">Not in this Campaign.</p>
          {canChangeInclusion ? (
            <Button
              variant="secondary"
              size="sm"
              iconStart={Plus}
              loading={inclusionSaving}
              loadingLabel={`Adding ${name}`}
              disabledReason={inclusionSaving ? undefined : inclusionBusyReason}
              onClick={() => onSetIncluded(true)}
            >
              {`Add ${name}`}
            </Button>
          ) : null}
        </div>
      )}
    </Card>
  );
}
