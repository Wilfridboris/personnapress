"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { BookOpen, ChevronLeft, ChevronRight, CircleCheck, Clock, Eye } from "lucide-react";
import { useCalendarArticles, useCalendarCampaigns, useReviewCampaigns } from "@/hooks/useCalendarCampaigns";
import { usePlatformConnections } from "@/hooks/usePlatformConnections";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useClientStore } from "@/lib/stores/useClientStore";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { ReviewList } from "@/components/calendar/ReviewList";
import {
  CALENDAR_PLATFORMS,
  buildCalendarEntries,
  dayCellDate,
  dayCellLabel,
  dayStripLabel,
  entryAccessibleName,
  entryTimeText,
  formatEntryTime,
  groupEntriesByDay,
  monthParam,
  parseMonthParam,
  parsePlatformParam,
  toDateKey,
  type CalendarEntry,
} from "@/lib/calendarEntries";
import { platformName } from "@/lib/publishReadiness";
import { cn } from "@/lib/utils";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function buildMonthGrid(year: number, month: number): Array<Date | null> {
  const firstDay = new Date(year, month, 1);
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: Array<Date | null> = [];
  for (let i = 0; i < firstDay.getDay(); i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(new Date(year, month, d));
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

function chunkArray<T>(arr: T[], size: number): T[][] {
  const result: T[][] = [];
  for (let i = 0; i < arr.length; i += size) result.push(arr.slice(i, i + size));
  return result;
}

const DAYS_OF_WEEK = [
  { short: "Sun", long: "Sunday" },
  { short: "Mon", long: "Monday" },
  { short: "Tue", long: "Tuesday" },
  { short: "Wed", long: "Wednesday" },
  { short: "Thu", long: "Thursday" },
  { short: "Fri", long: "Friday" },
  { short: "Sat", long: "Saturday" },
];

const ALL = "all";
/** Entries a desktop day cell shows before "{n} more". */
const MAX_PER_CELL = 3;

// ---------------------------------------------------------------------------
// Entries
// ---------------------------------------------------------------------------

function EntryMark({ entry, className }: { entry: CalendarEntry; className?: string }) {
  return entry.platform ? (
    <PlatformIcon platform={entry.platform} className={cn("shrink-0", className)} />
  ) : (
    <BookOpen className={cn("shrink-0", className)} aria-hidden="true" />
  );
}

function KindMark({ entry, className }: { entry: CalendarEntry; className?: string }) {
  const Icon = entry.kind === "published" ? CircleCheck : entry.kind === "sent" ? Eye : Clock;
  return (
    <Icon
      className={cn("shrink-0", entry.kind === "published" && !entry.held ? "text-success" : "text-graphite", className)}
      aria-hidden="true"
    />
  );
}

/**
 * One post in a desktop day cell: a small proof slip with the title, the
 * platform and format, and the time. Published slips carry a success edge,
 * scheduled ones an ink edge; a held one (Needs review with a time) is faint.
 * One that was sent with no answer says "May be live" and opens its question.
 */
function CalendarEntryLink({ entry }: { entry: CalendarEntry }) {
  return (
    <Link
      href={entry.href}
      draggable={false}
      onDragStart={(e) => e.preventDefault()}
      aria-label={entryAccessibleName(entry)}
      data-entry-kind={entry.kind}
      data-held={entry.held || undefined}
      className={cn(
        "block w-full min-w-0 border border-l-2 px-1.5 py-1 text-left font-body text-xs leading-snug",
        "motion-safe:transition-colors hover:border-ink",
        entry.held
          ? "border-border border-l-graphite bg-paper text-graphite"
          : entry.kind === "published"
            ? "border-border border-l-success bg-white text-ink"
            : "border-border border-l-ink bg-white text-ink"
      )}
    >
      <span className="block truncate font-medium">{entry.title}</span>
      <span className="mt-0.5 flex min-w-0 items-center gap-1 text-graphite">
        <EntryMark entry={entry} className="size-3" />
        <span className="truncate">{entry.label}</span>
      </span>
      {/* On its own line: a day is too narrow for both. */}
      {entry.late && <span className="mt-0.5 block text-graphite">Was due</span>}
      <span className="mt-0.5 flex items-center gap-1 tabular-nums text-graphite">
        <KindMark entry={entry} className="size-3" />
        {formatEntryTime(entry.at)}
      </span>
      {entry.held && <StatusBadge domain="campaign" status="needs_review" wrap className="mt-1" />}
      {entry.kind === "sent" && <StatusBadge domain="post" status="may_be_live" wrap className="mt-1" />}
    </Link>
  );
}

/** Mobile day panel row: full-width 44px target, same data as the desktop slip. */
function MobileDayEntry({ entry }: { entry: CalendarEntry }) {
  return (
    <li>
      <Link
        href={entry.href}
        draggable={false}
        aria-label={entryAccessibleName(entry)}
        className={cn(
          "flex min-h-11 w-full items-center gap-3 border-b border-border px-3 py-2 text-left font-body",
          entry.held ? "bg-paper text-graphite" : "text-ink"
        )}
      >
        <EntryMark entry={entry} className="size-4" />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm font-medium">{entry.title}</span>
          <span className="flex items-center gap-1 text-xs text-graphite">
            <KindMark entry={entry} className="size-3" />
            {entry.label}, {entryTimeText(entry)}
          </span>
        </span>
        {entry.held && <StatusBadge domain="campaign" status="needs_review" className="shrink-0" />}
        {entry.kind === "sent" && <StatusBadge domain="post" status="may_be_live" className="shrink-0" />}
      </Link>
    </li>
  );
}

// ---------------------------------------------------------------------------
// ContentCalendar
// ---------------------------------------------------------------------------

export function ContentCalendar() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isMobile = useIsMobile();

  const now = new Date();
  const { year: viewYear, month: viewMonth } = parseMonthParam(searchParams.get("month"), now);
  const platform = parsePlatformParam(searchParams.get("platform"));

  const {
    data: monthData,
    isLoading: campaignsLoading,
    isError,
    refetch,
  } = useCalendarCampaigns(activeClientId, viewYear, viewMonth);
  const articles = useCalendarArticles(activeClientId, viewYear, viewMonth);
  // One wait for both, so entries do not move under the reader. Articles that
  // fail are asked for again behind the Calendar, not in front of it.
  const isLoading = campaignsLoading || (articles.isLoading && articles.failureCount === 0 && !isError);
  const review = useReviewCampaigns(activeClientId);
  const { data: connections } = usePlatformConnections(activeClientId);

  const baseId = useId();
  const dayPanelId = `${baseId}-day-panel`;
  const dayPanelTitleId = `${baseId}-day-title`;
  const stripRef = useRef<HTMLDivElement>(null);

  /** Month and platform live in the URL; anything else there is kept. */
  function updateUrl(next: { month?: string; platform?: string | null }) {
    const params = new URLSearchParams(searchParams.toString());
    if (next.month) params.set("month", next.month);
    if (next.platform !== undefined) {
      if (next.platform) params.set("platform", next.platform);
      else params.delete("platform");
    }
    const qs = params.toString();
    router.replace(`${pathname ?? "/calendar"}${qs ? `?${qs}` : ""}`, { scroll: false });
  }

  function goToMonth(offset: number) {
    const target = new Date(viewYear, viewMonth + offset, 1);
    updateUrl({ month: monthParam(target.getFullYear(), target.getMonth()) });
  }

  const monthLabel = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric" }).format(
    new Date(viewYear, viewMonth, 1)
  );

  const grid = buildMonthGrid(viewYear, viewMonth);
  const weeks = chunkArray(grid, 7);
  const todayKey = toDateKey(now);
  const monthPrefix = `${monthParam(viewYear, viewMonth)}-`;

  // Entries outside the viewed month (a Campaign with posts in two months) are dropped.
  const inMonth = (e: CalendarEntry) => toDateKey(e.at).startsWith(monthPrefix);
  const campaigns = monthData?.items ?? [];
  const calendarArticles = articles.data?.items ?? null;
  const entries = buildCalendarEntries(campaigns, platform, now, calendarArticles).filter(inMonth);
  const entriesByDay = groupEntriesByDay(entries);
  const hasEntries = entries.length > 0;
  // Empty only because of the platform filter: say so and offer to clear it.
  const emptyByFilter =
    !hasEntries && !!platform && buildCalendarEntries(campaigns, null, now, calendarArticles).some(inMonth);
  const truncated = !!monthData?.truncated || !!articles.data?.truncated || !!review.data?.truncated;

  // Desktop day cells show MAX_PER_CELL entries; "{n} more" expands that day in place.
  const [expandedDays, setExpandedDays] = useState<ReadonlySet<string>>(() => new Set());
  function toggleDay(key: string) {
    setExpandedDays((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  // Platform filter: All plus every connected platform a post can go to. A
  // platform from the URL stays listed while connections load.
  const connected = new Set(
    (connections?.items ?? []).filter((c) => c.connected).map((c) => c.platform as string)
  );
  if (platform) connected.add(platform);
  const platformOptions: ChoiceOption<string>[] = [
    { value: ALL, label: "All" },
    ...CALENDAR_PLATFORMS.filter((p) => connected.has(p)).map((p) => ({
      value: p,
      label: platformName(p),
      icon: <PlatformIcon platform={p} className="size-3.5" />,
    })),
  ];

  // Mobile day strip selection. Defaults to today when it is in the viewed
  // month, else day 1; a month change resets it during render.
  const viewKey = monthPrefix;
  const defaultSelectedKey = todayKey.startsWith(monthPrefix) ? todayKey : `${monthPrefix}01`;
  const [selection, setSelection] = useState({ viewKey, key: defaultSelectedKey });
  if (selection.viewKey !== viewKey) {
    setSelection({ viewKey, key: defaultSelectedKey });
  }
  const selectedKey = selection.viewKey === viewKey ? selection.key : defaultSelectedKey;
  const [selY, selM, selD] = selectedKey.split("-").map(Number);
  const selectedLabel = new Date(selY, selM - 1, selD).toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
  const selectedEntries = entriesByDay.get(selectedKey) ?? [];

  const showStrip = isMobile && !isLoading && !isError;

  // Keep the selected day visible inside the horizontal strip.
  useEffect(() => {
    if (!showStrip) return;
    const strip = stripRef.current;
    const btn = strip?.querySelector<HTMLElement>(`[data-day-key="${selectedKey}"]`);
    if (!strip || !btn) return;
    // Align to the button's start edge so it agrees with `snap-start`.
    strip.scrollLeft += btn.getBoundingClientRect().left - strip.getBoundingClientRect().left;
  }, [showStrip, selectedKey]);

  const navButton =
    "inline-flex items-center justify-center border border-border p-2 text-ink hover:border-ink motion-safe:transition-colors max-md:min-h-11 max-md:min-w-11";

  return (
    <div className="xl:grid xl:grid-cols-[minmax(0,1fr)_18rem] xl:items-start xl:gap-8">
      <div className="min-w-0">
        {/* Month and navigation */}
        <div className="mb-4 flex items-center justify-between gap-4">
          <h2 className="font-display text-2xl font-bold tracking-tight text-ink">{monthLabel}</h2>
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => goToMonth(-1)} aria-label="Previous month" className={navButton}>
              <ChevronLeft className="size-4" aria-hidden="true" />
            </button>
            <button type="button" onClick={() => goToMonth(1)} aria-label="Next month" className={navButton}>
              <ChevronRight className="size-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {platformOptions.length > 1 && (
          <ChoiceGroup
            label="Platform"
            layout="segmented"
            options={platformOptions}
            value={platform ?? ALL}
            onChange={(value) => updateUrl({ platform: value === ALL ? null : value })}
            className="mb-4"
          />
        )}

        {truncated && (
          <InlineAlert tone="info" className="mb-4">
            Some posts or articles could not be shown. Narrow the month or filter.
          </InlineAlert>
        )}

        {!isLoading && !isError && articles.isError && (
          <InlineAlert
            tone="danger"
            className="mb-4"
            action={{
              children: "Try again",
              loading: articles.isFetching,
              loadingLabel: "Trying again",
              onClick: () => void articles.refetch(),
            }}
          >
            Your articles did not load, so some may be missing here.
          </InlineAlert>
        )}

        {isLoading ? (
          <SkeletonGroup label="Calendar">
            <Skeleton className="h-[400px] w-full" />
          </SkeletonGroup>
        ) : isError ? (
          <InlineAlert tone="danger" action={{ children: "Try again", onClick: () => void refetch() }}>
            The calendar did not load.
          </InlineAlert>
        ) : isMobile ? (
          <div>
            <div
              ref={stripRef}
              role="group"
              aria-label={`Days in ${monthLabel}`}
              className="flex overflow-x-auto snap-x snap-mandatory overscroll-x-contain border-t border-l border-border"
            >
              {grid.map((date) => {
                if (!date) return null;
                const key = toDateKey(date);
                const dayEntries = entriesByDay.get(key) ?? [];
                const count = dayEntries.length;
                const isSelected = key === selectedKey;
                const isToday = key === todayKey;
                return (
                  <button
                    key={key}
                    type="button"
                    data-day-key={key}
                    onClick={() => setSelection({ viewKey, key })}
                    aria-pressed={isSelected}
                    aria-controls={dayPanelId}
                    aria-label={dayStripLabel(date, dayEntries)}
                    className={cn(
                      "shrink-0 min-w-[56px] min-h-[64px] snap-start flex flex-col items-center justify-center gap-0.5 px-1 py-2",
                      "border-b border-r border-border font-body motion-safe:transition-colors",
                      isSelected ? "bg-ink text-paper" : isToday ? "bg-highlighter/30 text-ink" : "bg-paper text-ink"
                    )}
                  >
                    <span aria-hidden="true" className={cn("text-xs", isSelected ? "text-paper" : "text-graphite")}>
                      {date.toLocaleDateString("en-US", { weekday: "short" })}
                    </span>
                    <span aria-hidden="true" className="text-base font-bold leading-none tabular-nums">
                      {date.getDate()}
                    </span>
                    <span
                      aria-hidden="true"
                      className={cn(
                        "text-xs tabular-nums",
                        isSelected ? "text-paper" : count > 0 ? "text-ink" : "text-graphite"
                      )}
                    >
                      {count > 0 ? count : ""}
                    </span>
                  </button>
                );
              })}
            </div>

            <section id={dayPanelId} aria-labelledby={dayPanelTitleId} className="mt-4 border-t border-ink">
              <h3 id={dayPanelTitleId} aria-live="polite" className="py-3 font-body text-sm font-semibold text-ink">
                {selectedLabel}
              </h3>
              {selectedEntries.length === 0 ? (
                <EmptyState variant="inline" title="Nothing scheduled on this day." className="pb-2" />
              ) : (
                <ul className="border-t border-border">
                  {selectedEntries.map((entry) => (
                    <MobileDayEntry key={entry.id} entry={entry} />
                  ))}
                </ul>
              )}
            </section>
          </div>
        ) : (
          /*
           * Single role="grid" container owns both the header row and all week
           * rows, satisfying the ARIA grid ownership requirement.
           */
          <div role="grid" aria-label={`Content calendar for ${monthLabel}`} className="border-t border-l border-border">
            <div role="row" className="grid grid-cols-7">
              {DAYS_OF_WEEK.map((d) => (
                <div
                  key={d.short}
                  role="columnheader"
                  className="border-b border-r border-border px-2 py-1.5 text-center font-body text-label text-graphite"
                >
                  <abbr title={d.long} className="no-underline">
                    {d.short}
                  </abbr>
                </div>
              ))}
            </div>

            {weeks.map((week, wi) => (
              <div key={wi} role="row" className="grid grid-cols-7">
                {week.map((date, di) => {
                  if (!date) {
                    return (
                      <div
                        key={`empty-${wi}-${di}`}
                        role="gridcell"
                        className="min-h-[88px] border-b border-r border-border bg-paper-deep"
                      />
                    );
                  }
                  const key = toDateKey(date);
                  const dayEntries = entriesByDay.get(key) ?? [];
                  const isToday = key === todayKey;
                  const expanded = expandedDays.has(key);
                  const hiddenCount = dayEntries.length - MAX_PER_CELL;
                  const shown = expanded || hiddenCount <= 0 ? dayEntries : dayEntries.slice(0, MAX_PER_CELL);
                  return (
                    <div
                      key={key}
                      role="gridcell"
                      aria-label={dayCellLabel(date, dayEntries)}
                      className={cn(
                        "flex min-h-[88px] min-w-0 flex-col gap-1 border-b border-r border-border p-1.5",
                        isToday ? "bg-highlighter/30" : "bg-white"
                      )}
                    >
                      <span
                        className={cn(
                          "self-start px-1 font-body text-xs tabular-nums",
                          isToday ? "bg-ink font-bold text-paper" : "text-graphite"
                        )}
                      >
                        {date.getDate()}
                      </span>
                      {shown.map((entry) => (
                        <CalendarEntryLink key={entry.id} entry={entry} />
                      ))}
                      {hiddenCount > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleDay(key)}
                          aria-expanded={expanded}
                          aria-label={
                            expanded
                              ? `Show fewer on ${dayCellDate(date)}`
                              : `${hiddenCount} more on ${dayCellDate(date)}`
                          }
                          className="self-start px-1 py-0.5 font-body text-xs font-medium text-ink underline underline-offset-2 hover:text-graphite"
                        >
                          {expanded ? "Show fewer" : `${hiddenCount} more`}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        )}

        {!isLoading && !isError && hasEntries && (
          <p className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 font-body text-xs text-graphite">
            <span className="inline-flex items-center gap-1">
              <CircleCheck className="size-3 text-success" aria-hidden="true" />
              Published
            </span>
            <span className="inline-flex items-center gap-1">
              <Clock className="size-3" aria-hidden="true" />
              Scheduled
            </span>
          </p>
        )}

        {/* Empty month: only when loaded and nothing falls in this month */}
        {!isLoading && !isError && emptyByFilter && platform && (
          <EmptyState
            className="mt-6"
            headingLevel={3}
            title={`No ${platformName(platform)} posts this month.`}
            action={{ children: "Show all platforms", onClick: () => updateUrl({ platform: null }) }}
          />
        )}
        {!isLoading && !isError && !hasEntries && !emptyByFilter && (
          <EmptyState
            className="mt-6"
            headingLevel={3}
            title="Nothing went out or is scheduled this month."
            body="Posts and articles appear here on the day they go out."
            action={{ href: "/campaigns", children: "Go to Content" }}
          />
        )}
      </div>

      <div className="mt-10 xl:mt-0">
        <ReviewList
          campaigns={review.data?.items}
          isLoading={review.isLoading}
          isError={review.isError}
          platform={platform}
          onRetry={() => void review.refetch()}
          now={now}
        />
      </div>
    </div>
  );
}
