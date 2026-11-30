"use client";

import { useState, useMemo, useEffect, useId, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronLeft, ChevronRight, Clock } from "lucide-react";
import clsx from "clsx";
import { useCalendarCampaigns } from "@/hooks/useCalendarCampaigns";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useIsMobile } from "@/hooks/useIsMobile";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import { extractTitle } from "@/lib/utils";
import type { Campaign } from "@/lib/types";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function buildMonthGrid(year: number, month: number): Array<Date | null> {
  const firstDay = new Date(year, month, 1);
  const lastDay = new Date(year, month + 1, 0);
  const startDow = firstDay.getDay();
  const daysInMonth = lastDay.getDate();
  const cells: Array<Date | null> = [];
  for (let i = 0; i < startDow; i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(new Date(year, month, d));
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

function toDateKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function asUtcDate(iso: string): Date {
  const s = iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z";
  return new Date(s);
}

function campaignCalendarDateKey(campaign: Campaign): string | null {
  if (campaign.status === "published") {
    return toDateKey(asUtcDate(campaign.updated_at));
  }
  if (campaign.status === "approved" && campaign.scheduled_at) {
    return toDateKey(asUtcDate(campaign.scheduled_at));
  }
  return null;
}

function chunkArray<T>(arr: T[], size: number): T[][] {
  const result: T[][] = [];
  for (let i = 0; i < arr.length; i += size) result.push(arr.slice(i, i + size));
  return result;
}

// ---------------------------------------------------------------------------
// CalendarEntry sub-component
// ---------------------------------------------------------------------------

const DOW_LABELS: Record<string, string> = {
  Sun: "Sunday",
  Mon: "Monday",
  Tue: "Tuesday",
  Wed: "Wednesday",
  Thu: "Thursday",
  Fri: "Friday",
  Sat: "Saturday",
};

function CalendarEntry({
  campaign,
  onNavigate,
}: {
  campaign: Campaign;
  onNavigate: (id: string) => void;
}) {
  const publishedPlatforms = campaign.published_platforms ?? [];
  const title = campaign.blog_html
    ? extractTitle(campaign.blog_html)
    : (campaign.x_post?.trim() || null) ??
      (campaign.linkedin_post?.trim() || null) ??
      "Untitled post";
  const shortTitle = title.length > 24 ? title.slice(0, 24) + "…" : title;

  const timeLabel =
    campaign.status === "approved" && campaign.scheduled_at
      ? new Intl.DateTimeFormat("en-US", {
          hour: "numeric",
          minute: "2-digit",
        }).format(new Date(
          campaign.scheduled_at.endsWith("Z") || campaign.scheduled_at.includes("+")
            ? campaign.scheduled_at
            : campaign.scheduled_at + "Z"
        ))
      : null;

  const ariaLabel = `${shortTitle}: ${
    campaign.status === "published" ? "Published" : `Scheduled ${timeLabel}`
  }`;

  return (
    <button
      type="button"
      onClick={() => onNavigate(campaign.id)}
      draggable={false}
      onDragStart={(e) => e.preventDefault()}
      aria-label={ariaLabel}
      className={clsx(
        "w-full text-left px-1.5 py-0.5 text-[10px] font-body leading-tight",
        "border transition-colors cursor-pointer",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ink focus-visible:ring-offset-1",
        campaign.status === "published"
          ? "bg-success/10 border-success/30 text-success hover:bg-success/20"
          : "bg-border border-border text-graphite hover:border-ink hover:text-ink"
      )}
    >
      <span className="block truncate">{shortTitle}</span>
      <div className="flex items-center gap-0.5 mt-0.5">
        {campaign.status === "published" &&
          publishedPlatforms.map((p) => (
            <PlatformIcon key={p} platform={p} className="size-2.5 shrink-0" />
          ))}
        {timeLabel && (
          <>
            <Clock className="size-2.5 shrink-0 text-graphite" aria-hidden="true" />
            <span className="text-graphite">{timeLabel}</span>
          </>
        )}
      </div>
    </button>
  );
}

function entryTitle(campaign: Campaign): string {
  const fromBlog = campaign.blog_html ? extractTitle(campaign.blog_html).trim() : "";
  return (
    fromBlog ||
    campaign.x_post?.trim() ||
    campaign.linkedin_post?.trim() ||
    campaign.facebook_post?.trim() ||
    campaign.instagram_caption?.trim() ||
    campaign.threads_post?.trim() ||
    "Untitled post"
  );
}

/** Caps social post text used as a title so screen readers do not read a whole post. */
function shortLabel(title: string): string {
  return title.length > 80 ? `${title.slice(0, 80)}…` : title;
}

/** Mobile day panel row: full-width 44px target, same data as CalendarEntry. */
function MobileDayEntry({
  campaign,
  onNavigate,
}: {
  campaign: Campaign;
  onNavigate: (id: string) => void;
}) {
  const publishedPlatforms = campaign.published_platforms ?? [];
  const title = entryTitle(campaign);
  const isPublished = campaign.status === "published";
  const timeLabel =
    campaign.status === "approved" && campaign.scheduled_at
      ? new Intl.DateTimeFormat("en-US", {
          hour: "numeric",
          minute: "2-digit",
        }).format(asUtcDate(campaign.scheduled_at))
      : null;

  return (
    <li>
      <button
        type="button"
        onClick={() => onNavigate(campaign.id)}
        aria-label={`${shortLabel(title)}: ${isPublished ? "Published" : `Scheduled ${timeLabel ?? ""}`.trim()}`}
        className={clsx(
          "w-full min-h-[44px] flex items-center justify-between gap-3 px-3 py-2 text-left",
          "border-b border-[#E5E5E5] font-body text-sm text-ink",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-inset"
        )}
      >
        <span className="min-w-0 truncate">{title}</span>
        <span className="shrink-0 flex items-center gap-1.5 text-xs font-mono text-graphite">
          {isPublished ? (
            <>
              {publishedPlatforms.map((p) => (
                <PlatformIcon key={p} platform={p} className="size-3.5 shrink-0" />
              ))}
              <span className="uppercase tracking-wider text-success">Published</span>
            </>
          ) : (
            timeLabel && (
              <>
                <Clock className="size-3.5 shrink-0" aria-hidden="true" />
                <span>{timeLabel}</span>
              </>
            )
          )}
        </span>
      </button>
    </li>
  );
}

// ---------------------------------------------------------------------------
// ContentCalendar main component
// ---------------------------------------------------------------------------

export function ContentCalendar() {
  const router = useRouter();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const searchParams = useSearchParams();
  const monthParam = searchParams.get("month"); // "YYYY-MM" or null

  const now = new Date();
  const parsedYear  = monthParam ? parseInt(monthParam.slice(0, 4), 10) : NaN;
  const parsedMonth = monthParam ? parseInt(monthParam.slice(5, 7), 10) - 1 : NaN;
  const initialYear  = !isNaN(parsedYear)  ? parsedYear  : now.getFullYear();
  const initialMonth = !isNaN(parsedMonth) ? parsedMonth : now.getMonth();

  const [viewYear, setViewYear] = useState(initialYear);
  const [viewMonth, setViewMonth] = useState(initialMonth);

  const { data: campaigns, isLoading, isError } = useCalendarCampaigns(activeClientId);
  const isMobile = useIsMobile();
  const baseId = useId();
  const dayPanelId = `${baseId}-day-panel`;
  const dayPanelTitleId = `${baseId}-day-title`;
  const stripRef = useRef<HTMLDivElement>(null);

  function prevMonth() {
    if (viewMonth === 0) {
      setViewMonth(11);
      setViewYear((y) => y - 1);
    } else {
      setViewMonth((m) => m - 1);
    }
  }

  function nextMonth() {
    if (viewMonth === 11) {
      setViewMonth(0);
      setViewYear((y) => y + 1);
    } else {
      setViewMonth((m) => m + 1);
    }
  }

  const monthLabel = new Intl.DateTimeFormat("en-US", {
    month: "long",
    year: "numeric",
  }).format(new Date(viewYear, viewMonth, 1));

  const grid = buildMonthGrid(viewYear, viewMonth);
  const todayKey = toDateKey(now);
  const weeks = chunkArray(grid, 7);

  // Mobile day strip selection. Defaults to today when it is in the viewed
  // month, else day 1; a month change resets it during render.
  const viewKey = `${viewYear}-${viewMonth}`;
  const defaultSelectedKey = todayKey.startsWith(
    `${viewYear}-${String(viewMonth + 1).padStart(2, "0")}-`
  )
    ? todayKey
    : toDateKey(new Date(viewYear, viewMonth, 1));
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

  const campaignsByDate = useMemo(() => {
    const map = new Map<string, Campaign[]>();
    for (const c of campaigns ?? []) {
      const key = campaignCalendarDateKey(c);
      if (!key) continue;
      if (!map.has(key)) map.set(key, []);
      map.get(key)!.push(c);
    }
    return map;
  }, [campaigns]);

  // True only when campaigns are loaded and at least one falls in the viewed month.
  const hasVisibleCampaigns = useMemo(() => {
    for (const date of grid) {
      if (!date) continue;
      if (campaignsByDate.has(toDateKey(date))) return true;
    }
    return false;
  }, [grid, campaignsByDate]);

  function navigate(id: string) {
    router.push(`/campaigns/${id}`);
  }

  const selectedCampaigns = campaignsByDate.get(selectedKey) ?? [];

  return (
    <div className="select-none">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <h2 className="font-display text-2xl font-bold text-ink tracking-tight">
          {monthLabel}
        </h2>
        <div className="flex items-center gap-2">
          <button
            onClick={prevMonth}
            aria-label="Previous month"
            className="p-2 border border-border hover:border-ink hover:bg-ink hover:text-paper transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 max-md:inline-flex max-md:items-center max-md:justify-center max-md:min-h-[44px] max-md:min-w-[44px]"
          >
            <ChevronLeft className="size-4" aria-hidden="true" />
          </button>
          <button
            onClick={nextMonth}
            aria-label="Next month"
            className="p-2 border border-border hover:border-ink hover:bg-ink hover:text-paper transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 max-md:inline-flex max-md:items-center max-md:justify-center max-md:min-h-[44px] max-md:min-w-[44px]"
          >
            <ChevronRight className="size-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Calendar grid, skeleton, or error */}
      {isLoading ? (
        <div className="space-y-2 mt-4">
          <Skeleton className="h-[400px] w-full" />
        </div>
      ) : isError ? (
        <p className="mt-6 text-sm text-graphite font-body text-center">
          Failed to load campaigns. Please refresh to try again.
        </p>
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
              const count = campaignsByDate.get(key)?.length ?? 0;
              const isSelected = key === selectedKey;
              const isToday = key === todayKey;
              const fullDate = date.toLocaleDateString("en-US", {
                weekday: "long",
                month: "long",
                day: "numeric",
                year: "numeric",
              });
              return (
                <button
                  key={key}
                  type="button"
                  data-day-key={key}
                  onClick={() => setSelection({ viewKey, key })}
                  aria-pressed={isSelected}
                  aria-controls={dayPanelId}
                  aria-label={`${fullDate}, ${count === 0 ? "no campaigns" : `${count} campaign${count > 1 ? "s" : ""}`}`}
                  className={clsx(
                    "shrink-0 min-w-[56px] min-h-[64px] snap-start flex flex-col items-center justify-center gap-0.5 px-1 py-2",
                    "border-b border-r border-border transition-colors motion-reduce:transition-none",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-inset",
                    isSelected
                      ? "bg-ink text-paper"
                      : isToday
                        ? "bg-highlighter/30 text-ink"
                        : "bg-paper text-ink"
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={clsx(
                      "text-[10px] font-mono uppercase tracking-wider",
                      isSelected ? "text-paper" : "text-graphite"
                    )}
                  >
                    {date.toLocaleDateString("en-US", { weekday: "short" })}
                  </span>
                  <span aria-hidden="true" className="text-base font-mono font-bold leading-none">
                    {date.getDate()}
                  </span>
                  <span
                    aria-hidden="true"
                    className={clsx(
                      "text-[10px] font-mono",
                      isSelected ? "text-paper" : count > 0 ? "text-ink" : "text-graphite"
                    )}
                  >
                    {count > 0 ? count : ""}
                  </span>
                </button>
              );
            })}
          </div>

          <section
            id={dayPanelId}
            aria-labelledby={dayPanelTitleId}
            className="mt-4 border-t border-[#111111]"
          >
            <h3
              id={dayPanelTitleId}
              aria-live="polite"
              className="font-mono text-xs uppercase tracking-wider text-graphite py-3"
            >
              {selectedLabel}
            </h3>
            {selectedCampaigns.length === 0 ? (
              <p className="text-sm text-graphite font-body pb-2">
                Nothing scheduled on this day.
              </p>
            ) : (
              <ul className="border-t border-[#E5E5E5]">
                {selectedCampaigns.map((c) => (
                  <MobileDayEntry key={c.id} campaign={c} onNavigate={navigate} />
                ))}
              </ul>
            )}
          </section>
        </div>
      ) : (
        /*
         * Single role="grid" container owns both the header row and all week
         * rows, satisfying the ARIA grid ownership requirement (row must be
         * a descendant of grid).
         */
        <div
          role="grid"
          aria-label={`Content calendar for ${monthLabel}`}
          className="border-t border-l border-border"
        >
          {/* Day-of-week header — inside the grid for correct ARIA ownership */}
          <div role="row" className="grid grid-cols-7">
            {["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d) => (
              <div
                key={d}
                role="columnheader"
                className="border-b border-r border-border px-2 py-1.5 text-[10px] font-mono uppercase tracking-wider text-graphite text-center"
              >
                <abbr title={DOW_LABELS[d]}>{d}</abbr>
              </div>
            ))}
          </div>

          {/* One role="row" per week — required by ARIA grid pattern */}
          {weeks.map((week, wi) => (
            <div key={wi} role="row" className="grid grid-cols-7">
              {week.map((date, di) => {
                if (!date) {
                  return (
                    <div
                      key={`empty-${wi}-${di}`}
                      role="gridcell"
                      className="border-b border-r border-border min-h-[80px] bg-border/20"
                    />
                  );
                }
                const key = toDateKey(date);
                const dayCampaigns = campaignsByDate.get(key) ?? [];
                const count = dayCampaigns.length;
                const isToday = key === todayKey;
                const ariaLabel = `${date.toLocaleDateString("en-US", {
                  month: "long",
                  day: "numeric",
                  year: "numeric",
                })}, ${count === 0 ? "no campaigns" : `${count} campaign${count > 1 ? "s" : ""}`}`;

                return (
                  <div
                    key={key}
                    role="gridcell"
                    aria-label={ariaLabel}
                    className={clsx(
                      "border-b border-r border-border min-h-[80px] p-1.5 flex flex-col gap-1",
                      isToday && "bg-highlighter/30"
                    )}
                  >
                    <span
                      className={clsx(
                        "text-xs font-mono self-start px-1",
                        isToday ? "bg-ink text-paper font-bold" : "text-graphite"
                      )}
                    >
                      {date.getDate()}
                    </span>
                    {dayCampaigns.map((c) => (
                      <CalendarEntry
                        key={c.id}
                        campaign={c}
                        onNavigate={navigate}
                      />
                    ))}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      )}

      {/* Empty state — fires only when loaded and no campaigns fall in this month */}
      {!isLoading && !isError && !hasVisibleCampaigns && (
        <p className="mt-6 text-sm text-graphite font-body text-center">
          Nothing scheduled. Approve a campaign to see it here.
        </p>
      )}
    </div>
  );
}
