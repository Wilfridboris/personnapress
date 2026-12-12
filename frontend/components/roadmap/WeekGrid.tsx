"use client";

import { useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { clsx } from "clsx";
import { PostCard, getPlatformInfo } from "./PostCard";
import { PostEditPanel } from "./PostEditPanel";
import { Dialog } from "@/components/ui/Dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  dateFromKey,
  formatDayLabel,
  isSchedulable,
  localDateKey,
  postTime,
  weekDays,
} from "./planDates";
import type { RoadmapCampaignSummary, RoadmapStatus } from "@/lib/types";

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
  /** The week plan's status, for what the edit panel lets change. */
  planStatus?: RoadmapStatus;
}

interface DayRow {
  key: string;
  label: string;
  posts: RoadmapCampaignSummary[];
}

/** Below Tailwind's `sm` (640px) each day is a plain list. */
export const DAY_LIST_MEDIA_QUERY = "(max-width: 639.98px)";

function subscribeDayList(onChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const mq = window.matchMedia(DAY_LIST_MEDIA_QUERY);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

function isDayListViewport(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(DAY_LIST_MEDIA_QUERY).matches;
}

/** True below `sm`. Always false during SSR and hydration (one column either way). */
function useDayList(): boolean {
  return useSyncExternalStore(subscribeDayList, isDayListViewport, () => false);
}

/**
 * Columns of the posts in a day. Cards fill their column (no fixed width), so
 * the grid always fits the content area: one column below sm, then by the
 * room left beside the sidebar and, from lg, beside the day label.
 */
export const POST_GRID_CLASSES =
  "grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-2 xl:grid-cols-3 gap-3";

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

/** The editor's title: "Edit LinkedIn post", or "LinkedIn post" once published. */
export function editorTitle(campaign: RoadmapCampaignSummary): string {
  const label = getPlatformInfo(campaign).label;
  return campaign.status === "published" ? `${label} post` : `Edit ${label} post`;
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
  // The day label sits above the posts below lg, beside them from lg.
  return (
    <section
      aria-labelledby={headingId}
      data-testid="day-row"
      className="flex flex-col gap-2 py-4 border-b border-border lg:flex-row lg:gap-4"
    >
      <div className="shrink-0 lg:w-24">
        <h2 id={headingId} className="m-0 lg:pt-1 font-body text-sm font-semibold text-ink">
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
  asDayList,
  onRemove,
  onRestore,
  pending,
  onEdit,
  onUpdateCampaign,
}: {
  posts: RoadmapCampaignSummary[];
  asDayList: boolean;
  onRemove?: (id: string, fromKeyboard: boolean) => void;
  onRestore?: (id: string) => void;
  pending?: ReadonlyMap<string, "removing" | "restoring">;
  onEdit: (campaign: RoadmapCampaignSummary) => void;
  onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
}) {
  return (
    <ul
      data-testid={asDayList ? "day-list" : "day-grid"}
      className={clsx(
        "min-w-0 flex-1 list-none m-0 p-0",
        asDayList ? "flex flex-col gap-3" : POST_GRID_CLASSES
      )}
    >
      {posts.map((campaign) => (
        <li key={campaign.id} className="min-w-0">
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
  planStatus,
}: WeekGridProps) {
  // The open post is read from the live plan by id, so a refetched video and
  // fit reach the panel; it closes if the post leaves the plan.
  const [editingId, setEditingId] = useState<string | null>(null);
  const editingCampaign = editingId ? (campaigns.find((c) => c.id === editingId) ?? null) : null;
  const asDayList = useDayList();
  const baseId = useId();
  // Wraps the edit panel: its region is aria-busy while a save, an image
  // upload or a video upload or processing runs.
  const editorRef = useRef<HTMLDivElement>(null);
  // The Esc being handled was typed during IME composition.
  const composingEscRef = useRef(false);

  const isEditorOpen = editingCampaign !== null;
  // A post that left the plan (a refetch) does not reopen the editor if it
  // returns: forget it during render, the documented way to adjust state.
  if (editingId && !editingCampaign) setEditingId(null);
  useEffect(() => {
    if (!isEditorOpen) return;
    // Capture phase: runs before the Dialog's own Esc handler for the same key.
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") composingEscRef.current = e.isComposing;
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [isEditorOpen]);

  const { rows, notScheduled, removed } = groupPostsByDay(campaigns, weekStartDate);
  const notScheduledWaiting = notScheduled.some(isSchedulable);

  /** Esc, the backdrop and the close button: never mid-save, mid-upload or during IME composition. */
  function requestClose() {
    const composing = composingEscRef.current;
    composingEscRef.current = false;
    if (composing) return;
    if (editorRef.current?.querySelector('[aria-busy="true"]')) return;
    setEditingId(null);
  }

  const listProps = {
    asDayList,
    onRemove,
    onRestore,
    pending,
    onEdit: (campaign: RoadmapCampaignSummary) => setEditingId(campaign.id),
    onUpdateCampaign,
  };

  return (
    <>
      <div className="border-t border-border min-w-0" data-testid="week-grid">
        {rows.map((row) => (
          <PlanRow key={row.key} headingId={`${baseId}-row-${row.key}`} label={row.label}>
            {row.posts.length === 0 ? (
              <EmptyState variant="inline" title="No posts." className="lg:pt-1 min-w-0 flex-1" />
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
          <PlanRow headingId={`${baseId}-row-removed`} label={`Not included (${removed.length})`}>
            <PostList posts={removed} {...listProps} />
          </PlanRow>
        )}
      </div>

      {/* Kit Dialog sheet: focus moves in, Tab stays inside, Esc closes and
          focus returns to the card that opened it. */}
      <Dialog
        isOpen={editingCampaign !== null}
        onClose={requestClose}
        title={editingCampaign ? editorTitle(editingCampaign) : ""}
        variant="sheet"
      >
        {editingCampaign && (
          // The panel pads itself and bleeds its mobile action bar to the edges.
          <div ref={editorRef} className="-mx-6 -mb-6 -mt-4 flex flex-col max-md:flex-1">
            <PostEditPanel
              key={editingCampaign.id}
              campaign={editingCampaign}
              charLimit={getPlatformInfo(editingCampaign).charLimit}
              postText={getPlatformInfo(editingCampaign).postText}
              platformLabel={getPlatformInfo(editingCampaign).label}
              readOnly={editingCampaign.status === "published"}
              planStatus={planStatus}
              onClose={() => setEditingId(null)}
              onUpdate={(updates) => onUpdateCampaign(editingCampaign.id, updates)}
            />
          </div>
        )}
      </Dialog>
    </>
  );
}
