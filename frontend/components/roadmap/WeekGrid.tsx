"use client";

import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { X } from "lucide-react";
import clsx from "clsx";
import { PostCard, getPlatformInfo } from "./PostCard";
import { PostEditPanel } from "./PostEditPanel";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useKeyboardOffset } from "@/hooks/useKeyboardOffset";
import { getFocusableElements, trapTabKey } from "@/lib/focus";
import { MODAL_CLOSE_BUTTON_CLASSES } from "@/components/ui/Modal";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  dateFromKey,
  formatDayLabel,
  isSchedulable,
  localDateKey,
  postTime,
  weekDays,
} from "./planDates";
import type { RoadmapCampaignSummary } from "@/lib/types";

interface WeekGridProps {
  campaigns: RoadmapCampaignSummary[];
  weekStartDate: string | null;
  /** Given only on a ready plan: waiting posts can be removed. */
  onRemove?: (id: string, fromKeyboard: boolean) => void;
  /** Given only on a ready plan: removed posts can be restored. */
  onRestore?: (id: string) => void;
  /** Posts with a remove or restore in flight. */
  pending?: ReadonlyMap<string, "removing" | "restoring">;
  onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
}

interface DayRow {
  key: string;
  label: string;
  posts: RoadmapCampaignSummary[];
}

/**
 * One row per local day: the plan's 7 days always, then any later (or
 * earlier) day a post falls on, in date order. Posts with no time and
 * removed posts are returned apart.
 */
export function groupPostsByDay(
  campaigns: RoadmapCampaignSummary[],
  weekStartDate: string | null
): { rows: DayRow[]; notScheduled: RoadmapCampaignSummary[]; removed: RoadmapCampaignSummary[] } {
  const byKey = new Map<string, RoadmapCampaignSummary[]>();
  for (const day of weekDays(weekStartDate)) byKey.set(localDateKey(day), []);
  const notScheduled: RoadmapCampaignSummary[] = [];
  const removed: RoadmapCampaignSummary[] = [];

  for (const campaign of campaigns) {
    if (campaign.status === "rejected") {
      removed.push(campaign);
      continue;
    }
    const time = postTime(campaign);
    if (!time) {
      notScheduled.push(campaign);
      continue;
    }
    const key = localDateKey(time);
    const list = byKey.get(key);
    if (list) list.push(campaign);
    else byKey.set(key, [campaign]);
  }

  const timeOf = (c: RoadmapCampaignSummary) => postTime(c)?.getTime() ?? 0;
  const rows = [...byKey.entries()]
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([key, posts]) => ({
      key,
      label: formatDayLabel(dateFromKey(key)),
      posts: [...posts].sort((a, b) => timeOf(a) - timeOf(b)),
    }));
  return { rows, notScheduled, removed };
}

function PlanRow({
  headingId,
  label,
  note,
  children,
}: {
  headingId: string;
  label: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={headingId}
      data-testid="day-row"
      className="flex gap-4 py-4 border-b border-[#E5E5E5] max-sm:flex-col max-sm:gap-2"
    >
      <div className="w-24 shrink-0 max-sm:w-auto">
        <h2 id={headingId} className="m-0 pt-1 font-mono text-xs text-ink uppercase tracking-[0.08em]">
          {label}
        </h2>
        {note && <p className="font-body text-xs text-graphite mt-1">{note}</p>}
      </div>
      {children}
    </section>
  );
}

function PostList({
  posts,
  onRemove,
  onRestore,
  pending,
  onEdit,
  onUpdateCampaign,
}: {
  posts: RoadmapCampaignSummary[];
  onRemove?: (id: string, fromKeyboard: boolean) => void;
  onRestore?: (id: string) => void;
  pending?: ReadonlyMap<string, "removing" | "restoring">;
  onEdit: (campaign: RoadmapCampaignSummary) => void;
  onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
}) {
  return (
    <ul className="flex flex-wrap gap-3 min-w-0 flex-1 list-none m-0 p-0">
      {posts.map((campaign) => (
        <li key={campaign.id} className="w-[208px] max-w-full">
          <PostCard
            campaign={campaign}
            scheduledFor={campaign.scheduled_for}
            onRemove={
              onRemove && campaign.status === "pending_approval"
                ? (fromKeyboard) => onRemove(campaign.id, fromKeyboard)
                : undefined
            }
            onRestore={
              onRestore && campaign.status === "rejected" ? () => onRestore(campaign.id) : undefined
            }
            pending={pending?.get(campaign.id) ?? null}
            onEdit={() => onEdit(campaign)}
            onUpdate={(updates) => onUpdateCampaign(campaign.id, updates)}
          />
        </li>
      ))}
    </ul>
  );
}

export function WeekGrid({
  campaigns,
  weekStartDate,
  onRemove,
  onRestore,
  pending,
  onUpdateCampaign,
}: WeekGridProps) {
  const [editingCampaign, setEditingCampaign] = useState<RoadmapCampaignSummary | null>(null);
  const isMobile = useIsMobile();
  const prefersReducedMotion = useReducedMotion();
  const keyboardOffset = useKeyboardOffset(editingCampaign !== null && isMobile);
  const baseId = useId();
  const editorTitleId = `${baseId}-editor-title`;
  const drawerRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const { rows, notScheduled, removed } = groupPostsByDay(campaigns, weekStartDate);
  const notScheduledWaiting = notScheduled.some(isSchedulable);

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

  const listProps = { onRemove, onRestore, pending, onEdit: openEditor, onUpdateCampaign };

  return (
    <>
    <div className="border-t border-[#E5E5E5] min-w-0" data-testid="week-grid">
      {rows.map((row) => (
        <PlanRow key={row.key} headingId={`${baseId}-row-${row.key}`} label={row.label}>
          {row.posts.length === 0 ? (
            <EmptyState variant="inline" title="No posts." className="pt-1 min-w-0 flex-1" />
          ) : (
            <PostList posts={row.posts} {...listProps} />
          )}
        </PlanRow>
      ))}
      {notScheduled.length > 0 && (
        <PlanRow
          headingId={`${baseId}-row-not-scheduled`}
          label="Not scheduled"
          note={notScheduledWaiting ? "Connect an account or blog to schedule these." : undefined}
        >
          <PostList posts={notScheduled} {...listProps} />
        </PlanRow>
      )}
      {removed.length > 0 && (
        <PlanRow headingId={`${baseId}-row-removed`} label={`Removed (${removed.length})`}>
          <PostList posts={removed} {...listProps} />
        </PlanRow>
      )}
    </div>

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
