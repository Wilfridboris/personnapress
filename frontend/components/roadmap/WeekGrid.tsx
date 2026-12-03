"use client";

import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ChevronDown, X } from "lucide-react";
import clsx from "clsx";
import { PostCard, getPlatformInfo } from "./PostCard";
import { PostEditPanel } from "./PostEditPanel";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useKeyboardOffset } from "@/hooks/useKeyboardOffset";
import { getFocusableElements, trapTabKey } from "@/lib/focus";
import { MODAL_CLOSE_BUTTON_CLASSES } from "@/components/ui/Modal";
import { asUtcDate } from "@/lib/utcDate";
import type { RoadmapCampaignSummary } from "@/lib/types";

const DAY_ABBRS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function getWeekDates(weekStartDate: string | null): Date[] {
  const base = weekStartDate ? new Date(weekStartDate + "T00:00:00") : getMondayOfCurrentWeek();
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(base);
    d.setDate(d.getDate() + i);
    return d;
  });
}

function getMondayOfCurrentWeek(): Date {
  const today = new Date();
  const day = today.getDay();
  const diff = day === 0 ? -6 : 1 - day;
  const monday = new Date(today);
  monday.setDate(today.getDate() + diff);
  return monday;
}

function getDayIndex(scheduledFor: string | null): number {
  if (!scheduledFor) return -1;
  const d = asUtcDate(scheduledFor);
  const day = d.getDay();
  return day === 0 ? 6 : day - 1;
}

interface WeekGridProps {
  campaigns: RoadmapCampaignSummary[];
  weekStartDate: string | null;
  removedIds: Set<string>;
  /** Omitted on an approved plan: posts can no longer be removed from it. */
  onRemove?: (id: string) => void;
  onUndo: (id: string) => void;
  onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
}

export function WeekGrid({
  campaigns,
  weekStartDate,
  removedIds,
  onRemove,
  onUndo,
  onUpdateCampaign,
}: WeekGridProps) {
  const weekDates = getWeekDates(weekStartDate);
  const [editingCampaign, setEditingCampaign] = useState<RoadmapCampaignSummary | null>(null);
  const isMobile = useIsMobile();
  const prefersReducedMotion = useReducedMotion();
  const keyboardOffset = useKeyboardOffset(editingCampaign !== null && isMobile);
  const baseId = useId();
  const editorTitleId = `${baseId}-editor-title`;
  const drawerRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const campaignsByDay: RoadmapCampaignSummary[][] = Array.from(
    { length: 7 },
    () => []
  );
  const unscheduled: RoadmapCampaignSummary[] = [];

  for (const campaign of campaigns) {
    const idx = getDayIndex(campaign.scheduled_for);
    if (idx >= 0 && idx < 7) {
      campaignsByDay[idx].push(campaign);
    } else {
      unscheduled.push(campaign);
    }
  }

  // Distribute unscheduled campaigns across days evenly
  let dayIdx = 0;
  for (const campaign of unscheduled) {
    campaignsByDay[dayIdx].push(campaign);
    dayIdx = (dayIdx + 1) % 7;
  }

  // Mobile accordion: the first day with posts starts expanded, and again
  // whenever a different week is shown (state adjusted during render).
  const firstDayWithPosts = campaignsByDay.findIndex((day) => day.length > 0);
  const initialExpanded = () => new Set<number>(firstDayWithPosts >= 0 ? [firstDayWithPosts] : []);
  const [expandedDays, setExpandedDays] = useState<Set<number>>(initialExpanded);
  const [expandedWeek, setExpandedWeek] = useState(weekStartDate);
  if (expandedWeek !== weekStartDate) {
    setExpandedWeek(weekStartDate);
    setExpandedDays(initialExpanded());
  }

  function toggleDay(i: number) {
    setExpandedDays((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }

  function openEditor(campaign: RoadmapCampaignSummary) {
    const active = document.activeElement;
    openerRef.current = active instanceof HTMLElement ? active : null;
    setEditingCampaign(campaign);
  }

  function closeEditor() {
    setEditingCampaign(null);
  }

  const isEditorOpen = editingCampaign !== null;

  // Dialog behavior on both breakpoints: focus moves in, Esc closes, Tab stays
  // inside, focus returns to the element that opened the editor.
  useEffect(() => {
    if (!isEditorOpen) return;
    const panel = drawerRef.current;
    if (panel) getFocusableElements(panel)[0]?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Ignore IME composition, and never close mid-save or mid-upload
        // (Cancel is disabled then too, and errors must stay visible).
        if (e.isComposing) return;
        if (drawerRef.current?.querySelector('[aria-busy="true"]')) return;
        e.preventDefault();
        setEditingCampaign(null);
        return;
      }
      if (drawerRef.current) trapTabKey(e, drawerRef.current);
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener && opener.isConnected) opener.focus();
    };
  }, [isEditorOpen]);

  // Below md the editor is a full-screen takeover: lock page scroll behind it.
  useEffect(() => {
    if (!isEditorOpen || !isMobile) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isEditorOpen, isMobile]);

  function renderPostCards(dayCampaigns: RoadmapCampaignSummary[]) {
    return dayCampaigns.map((campaign) => (
      <PostCard
        key={campaign.id}
        campaign={campaign}
        scheduledFor={campaign.scheduled_for}
        isRemoved={removedIds.has(campaign.id)}
        onRemove={onRemove ? () => onRemove(campaign.id) : undefined}
        onUndo={() => onUndo(campaign.id)}
        onEdit={() => openEditor(campaign)}
        onUpdate={(updates) => onUpdateCampaign(campaign.id, updates)}
      />
    ));
  }

  const emptyDay = (
    <div className="border border-dashed border-[#E5E5E5] flex items-center justify-center py-6">
      <p className="font-body text-xs text-graphite">No posts this day</p>
    </div>
  );

  return (
    <>
    {isMobile ? (
      <div className="border-t border-[#E5E5E5]" data-testid="week-accordion">
        {weekDates.map((date, i) => {
          const abbr = DAY_ABBRS[i];
          const dateLabel = date.toLocaleDateString("en-US", {
            month: "short",
            day: "numeric",
          });
          const dayCampaigns = campaignsByDay[i];
          const count = dayCampaigns.length;
          const isExpanded = expandedDays.has(i);
          const panelId = `${baseId}-day-${i}`;

          return (
            <div key={i} className="border-b border-[#E5E5E5]">
              <h3 className="m-0">
              <button
                type="button"
                id={`${panelId}-toggle`}
                onClick={() => toggleDay(i)}
                aria-expanded={isExpanded}
                aria-controls={panelId}
                className="w-full min-h-[44px] flex items-center justify-between gap-3 px-1 py-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-inset"
              >
                <span className="font-body text-xs text-ink uppercase tracking-[0.08em]">
                  {abbr} {dateLabel}
                </span>
                <span className="flex items-center gap-2">
                  <span className="font-mono text-xs text-graphite">
                    {count} post{count === 1 ? "" : "s"}
                  </span>
                  <ChevronDown
                    className={clsx(
                      "size-4 text-ink transition-transform duration-200 motion-reduce:transition-none",
                      isExpanded && "rotate-180"
                    )}
                    aria-hidden="true"
                  />
                </span>
              </button>
              </h3>
              <div
                id={panelId}
                role="region"
                aria-labelledby={`${panelId}-toggle`}
                hidden={!isExpanded}
                className="flex flex-col gap-2 pb-4"
              >
                {isExpanded && (count === 0 ? emptyDay : renderPostCards(dayCampaigns))}
              </div>
            </div>
          );
        })}
      </div>
    ) : (
    <div className="overflow-x-auto pb-3 -mx-4 px-4 lg:-mx-0 lg:px-0">
      <div
        className="grid gap-3"
        style={{
          gridTemplateColumns: "repeat(7, minmax(180px, 1fr))",
          minWidth: "1260px",
        }}
      >
      {weekDates.map((date, i) => {
        const abbr = DAY_ABBRS[i];
        const dateLabel = date.toLocaleDateString("en-US", {
          month: "short",
          day: "numeric",
        });
        const dayCampaigns = campaignsByDay[i];

        return (
          <div key={i} className="flex flex-col gap-2">
            <p className="font-body text-xs text-graphite uppercase tracking-[0.08em] pb-1 border-b border-[#E5E5E5]">
              {abbr} {dateLabel}
            </p>

            {dayCampaigns.length === 0 ? emptyDay : renderPostCards(dayCampaigns)}
          </div>
        );
      })}
      </div>
    </div>
    )}

    <AnimatePresence>
      {editingCampaign && (
        <motion.div
          key="backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: prefersReducedMotion ? 0 : 0.15 }}
          className="fixed inset-0 z-40 bg-black/20 max-md:z-[60]"
          onClick={closeEditor}
          aria-hidden="true"
        />
      )}
      {editingCampaign && (
        <motion.div
          key={`drawer-${editingCampaign.id}`}
          ref={drawerRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={editorTitleId}
          initial={{ x: "100%" }}
          animate={{ x: 0 }}
          exit={{ x: "100%" }}
          transition={
            prefersReducedMotion
              ? { duration: 0 }
              : { type: "spring", stiffness: 300, damping: 30 }
          }
          style={{ "--kb-offset": `${keyboardOffset}px` } as CSSProperties}
          className={clsx(
            "fixed inset-y-0 right-0 z-50 w-[480px] max-w-full bg-[#F9F9F6] border-l border-[#111111] shadow-[-4px_0px_0px_#111111] overflow-y-auto flex flex-col",
            "max-md:inset-0 max-md:z-[60] max-md:w-full max-md:bg-[#FFFFFF] max-md:border-l-0 max-md:shadow-none max-md:overscroll-contain"
          )}
        >
          <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5E5E5] max-md:py-2">
            <p
              id={editorTitleId}
              className="font-body text-xs text-graphite uppercase tracking-[0.08em]"
            >
              {editingCampaign.status === "published"
                ? `Published ${getPlatformInfo(editingCampaign).label} post`
                : `Editing ${getPlatformInfo(editingCampaign).label} post`}
            </p>
            <button
              type="button"
              aria-label="Close editor"
              onClick={closeEditor}
              className={MODAL_CLOSE_BUTTON_CLASSES}
            >
              <X className="w-4 h-4 max-md:w-5 max-md:h-5" aria-hidden="true" />
            </button>
          </div>
          <PostEditPanel
            campaign={editingCampaign}
            charLimit={getPlatformInfo(editingCampaign).charLimit}
            postText={getPlatformInfo(editingCampaign).postText}
            platformLabel={getPlatformInfo(editingCampaign).label}
            readOnly={editingCampaign.status === "published"}
            onClose={closeEditor}
            onUpdate={(updates) => {
              onUpdateCampaign(editingCampaign.id, updates);
              setEditingCampaign((prev) => prev ? { ...prev, ...updates } : null);
            }}
          />
        </motion.div>
      )}
    </AnimatePresence>
    </>
  );
}
