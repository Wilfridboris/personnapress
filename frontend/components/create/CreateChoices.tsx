"use client";

import { createElement, useId } from "react";
import { BookOpen, CalendarRange, ImagePlay, PenLine, Scissors, type LucideIcon } from "lucide-react";
import { Card, CardLink } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonGroup, Skeleton } from "@/components/ui/Skeleton";
import { useSubscription } from "@/hooks/useSubscription";
import { useClientStore } from "@/lib/stores/useClientStore";
import { isUnlimited } from "@/lib/plans/limits";
import { allowanceUsageLine, planBlockedAction, planBlockedReason } from "@/lib/plans/blocked";
import { cn } from "@/lib/utils";
import type { SubscriptionInfo } from "@/lib/types";

type ChoiceKey = "notes" | "article" | "media" | "clips" | "plan";

interface Choice {
  key: ChoiceKey;
  icon: LucideIcon;
  title: string;
  description: string;
  href: string;
  /** Why the choice is unavailable; the card is disabled when set. */
  reason?: string;
  /** Disabled with no reason of its own (the alert above explains). */
  blocked?: boolean;
  /** A quiet usage line under the description ("1 of 4 week plans used this month."). */
  usage?: string | null;
}

// UTC so the day matches the billing cycle date the backend stores.
const RESET_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

/**
 * "1 Jan", or null when the date is missing, unreadable or already past (a
 * stale cycle end would name a reset that has happened).
 */
export function formatResetDate(value: string | null | undefined, now: number = Date.now()): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime()) || date.getTime() <= now) return null;
  return RESET_DATE.format(date);
}

/**
 * The alert for an account that cannot create anything, or null: the upgrade
 * banner's sentence for a trial that ended, a payment that is due or a
 * canceled plan (s37), so the dialog and the banner say the same thing.
 */
export function blockedMessage(status: string | undefined): string | null {
  return planBlockedReason(status, "long");
}

function campaignLimitReason(sub: SubscriptionInfo): string | undefined {
  const limit = sub.plan_limits?.campaigns;
  if (typeof limit !== "number" || isUnlimited(limit)) return undefined;
  if (sub.campaigns_used < limit) return undefined;
  const reset = formatResetDate(sub.billing_cycle_end);
  return `You have used ${limit} of ${limit} Campaigns this month.${reset ? ` Resets on ${reset}.` : ""}`;
}

function roadmapLimitReason(sub: SubscriptionInfo): string | undefined {
  const limit = sub.plan_limits?.roadmaps;
  if (typeof limit !== "number" || isUnlimited(limit)) return undefined;
  return sub.roadmaps_used >= limit ? "You have used all week plans for this month." : undefined;
}

function usageLine(sub: SubscriptionInfo): string | null {
  return allowanceUsageLine(sub.campaigns_used, sub.plan_limits?.campaigns, "Campaigns");
}

function weekPlanUsageLine(sub: SubscriptionInfo): string | null {
  return allowanceUsageLine(sub.roadmaps_used, sub.plan_limits?.roadmaps, "week plans");
}

export interface CreateChoicesProps {
  /** Runs when a choice (or "New client", "See plans") is followed: the dialog closes. */
  onChoose?: () => void;
  className?: string;
}

/**
 * The Create choices (kit 5.2 and 5.4): one card link per way to start, with
 * every limit shown before the user starts. Shared by the Create dialog and
 * the empty Dashboard and Content lists. While the subscription is loading or
 * failed to load, every card is enabled and no usage line shows.
 */
export function CreateChoices({ onChoose, className }: CreateChoicesProps) {
  const baseId = useId();
  const alertId = `${baseId}-blocked`;
  const activeClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients) ?? [];
  const isInitialized = useClientStore((s) => s.isInitialized);
  const loadFailed = useClientStore((s) => s.loadFailed);
  const { data: subscription } = useSubscription();

  // Until the Clients are known, "no client" is not known either.
  if (!activeClientId && !isInitialized) {
    return (
      <SkeletonGroup label="Create choices" className={cn("space-y-3", className)}>
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-full" />
      </SkeletonGroup>
    );
  }

  // The list failed: do not tell someone with Clients to create one.
  if (!activeClientId && loadFailed) {
    return (
      <p role="alert" className={cn("text-sm text-ink text-pretty", className)}>
        Your Clients could not be loaded. Refresh the page to try again.
      </p>
    );
  }

  if (!activeClientId) {
    return (
      <div className={cn("space-y-4", className)}>
        <p className="text-sm text-ink text-pretty">Create a Client first. Everything you make belongs to one.</p>
        <Button href="/clients/new" onClick={onChoose}>
          New client
        </Button>
      </div>
    );
  }

  const clientName = clients.find((c) => c.id === activeClientId)?.name;
  const blocked = blockedMessage(subscription?.status);
  // "Update payment" to Billing when a payment is due, otherwise "See plans".
  const blockedAction = planBlockedAction(subscription?.status);

  const choices: Choice[] = ([
    {
      key: "notes",
      icon: PenLine,
      title: "Write from my notes",
      description: `Paste notes or talk them through. PersonPress writes the article and posts in ${
        clientName ? `${clientName}'s` : "your Client's"
      } voice.`,
      href: "/campaigns/new",
      reason: subscription && !blocked ? campaignLimitReason(subscription) : undefined,
    },
    {
      // An article is not a Campaign: the monthly Campaign limit does not hold it.
      key: "article",
      icon: BookOpen,
      title: "Write an article",
      description: "Write it yourself in Blog, then publish it now or schedule it.",
      href: "/articles/new",
    },
    {
      key: "media",
      icon: ImagePlay,
      title: "Post my media",
      description: "Start from a video or images. Pick where it goes, then review the text.",
      href: "/campaigns/new/media",
      reason: subscription && !blocked ? campaignLimitReason(subscription) : undefined,
    },
    {
      key: "clips",
      icon: Scissors,
      title: "Make clips from a recording",
      description: "Open a long video, find the best moments and post them as clips.",
      href: `/clients/${encodeURIComponent(activeClientId)}/clips?open=1`,
    },
    {
      key: "plan",
      icon: CalendarRange,
      title: "Plan my week",
      description: "A week of posts from one brief, scheduled across your platforms.",
      href: "/roadmap/new",
      reason: subscription && !blocked ? roadmapLimitReason(subscription) : undefined,
      usage: subscription && !blocked ? weekPlanUsageLine(subscription) : null,
    },
  ] satisfies Choice[]).map((choice) => ({ ...choice, blocked: !!blocked }));

  const usage = subscription && !blocked ? usageLine(subscription) : null;

  return (
    <div className={cn("space-y-4", className)}>
      {blocked && (
        <InlineAlert tone="act" action={{ href: blockedAction.href, onClick: onChoose, children: blockedAction.label }}>
          <span id={alertId}>{blocked}</span>
        </InlineAlert>
      )}

      <ul className="space-y-3">
        {choices.map((choice) => {
          const disabled = choice.blocked || !!choice.reason;
          const descId = `${baseId}-${choice.key}-desc`;
          const reasonId = `${baseId}-${choice.key}-reason`;
          const usageId = `${baseId}-${choice.key}-usage`;
          return (
            <Card
              key={choice.key}
              as="li"
              interactive={!disabled}
              data-create-choice={choice.key}
              className="flex items-start gap-4"
            >
              {createElement(choice.icon, {
                className: cn("mt-0.5 size-5 shrink-0 text-ink", disabled && "opacity-40"),
                "aria-hidden": true,
              })}
              <div className="min-w-0 flex-1">
                <h3 className={cn("font-body text-base font-semibold leading-snug", disabled && "opacity-40")}>
                  <CardLink
                    href={choice.href}
                    disabled={disabled}
                    onClick={onChoose}
                    aria-describedby={[descId, choice.usage && usageId, choice.reason && reasonId, choice.blocked && alertId]
                      .filter(Boolean)
                      .join(" ")}
                  >
                    {choice.title}
                  </CardLink>
                </h3>
                <p id={descId} className={cn("mt-1 text-sm text-graphite text-pretty", disabled && "opacity-40")}>
                  {choice.description}
                </p>
                {choice.usage && (
                  <p id={usageId} className={cn("mt-1 text-sm text-graphite", disabled && "opacity-40")}>
                    {choice.usage}
                  </p>
                )}
                {choice.reason && (
                  <p id={reasonId} className="mt-2 text-sm text-ink text-pretty">
                    {choice.reason}
                  </p>
                )}
              </div>
            </Card>
          );
        })}
      </ul>

      {usage && <p className="text-sm text-graphite">{usage}</p>}
    </div>
  );
}
