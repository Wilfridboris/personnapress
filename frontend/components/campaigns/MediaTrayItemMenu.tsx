"use client";

import { Download, ImageUp, Pencil, RefreshCw, RotateCcw, Star, Trash2, X } from "lucide-react";
import { Menu, type MenuItem } from "@/components/ui/Menu";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { expiryLine, itemName, usedInLine, type ItemUse, type TrayItem } from "@/lib/mediaTray";

export type TrayAction = "feature" | "alt" | "download" | "replace" | "remove" | "retry" | "cancel";

export const FEATURED_REMOVE_REASON = "Make another image featured first.";
export const PUBLISHED_REMOVE_REASON = "It is part of a published post.";

export interface TrayMenuOptions {
  /** No add, replace, remove or make featured (a Campaign whose posts cannot change now). */
  readOnly: boolean;
  /** Alt text can change (never while the Campaign is publishing or scheduled). */
  altEditable: boolean;
  /**
   * Why Replace and Remove wait: the posts that use the item have not
   * loaded, so the swap and the Remove warning cannot be right yet.
   */
  postsBlocked?: string;
  /** A published post holds the item, so the server would refuse to remove it. */
  heldByPublished?: boolean;
}

/**
 * The actions an item offers (Story 34-19). Read-only keeps Download for a
 * video, and alt text for images no published post uses, while alt text can
 * change.
 */
export function trayMenuItems(
  item: TrayItem,
  uses: ItemUse[],
  { readOnly, altEditable, postsBlocked, heldByPublished }: TrayMenuOptions,
  onAction: (action: TrayAction) => void,
): MenuItem[] {
  const entry = (action: TrayAction, label: string, icon: MenuItem["icon"], extra: Partial<MenuItem> = {}): MenuItem => ({
    id: action,
    label,
    icon,
    onSelect: () => onAction(action),
    ...extra,
  });
  const removeEntry = entry("remove", "Remove", Trash2, { tone: "danger" });
  const blocked = (menuItem: MenuItem): MenuItem => (postsBlocked ? { ...menuItem, disabledReason: postsBlocked } : menuItem);

  if (item.local) {
    if (item.state === "failed") return [entry("retry", "Retry", RotateCcw), removeEntry];
    return item.kind === "video" && item.state === "uploading" ? [entry("cancel", "Cancel upload", X)] : [];
  }
  // The file is gone. A post that is not out yet and still holds it needs another one.
  if (item.state === "removed") {
    return !readOnly && uses.some((u) => !u.published) ? [blocked(entry("replace", "Replace", RefreshCw))] : [];
  }
  if (item.state === "expired") return readOnly ? [] : [blocked(removeEntry)];
  if (item.unconfirmed) return readOnly ? [] : [entry("retry", "Retry", RotateCcw), blocked(removeEntry)];

  const out: MenuItem[] = [];
  if (item.kind === "image") {
    if (!item.featured && !readOnly) out.push(entry("feature", "Make featured image", Star));
    if (altEditable && !uses.some((u) => u.published)) out.push(entry("alt", "Edit alt text", Pencil));
  }
  if (item.kind === "video" && item.url) out.push(entry("download", "Download", Download));
  if (!readOnly) {
    out.push(blocked(entry("replace", "Replace", item.kind === "image" ? ImageUp : RefreshCw)));
    const reason = item.featured ? FEATURED_REMOVE_REASON : heldByPublished ? PUBLISHED_REMOVE_REASON : null;
    out.push(reason ? { ...removeEntry, disabledReason: reason } : blocked(removeEntry));
  }
  return out;
}

interface MediaTrayItemProps {
  item: TrayItem;
  /** 1-based place in the tray, and the tray's length. */
  index: number;
  total: number;
  /** 1-based place among the items of its kind ("video 1" counts videos only). */
  kindIndex: number;
  uses: ItemUse[];
  menu: TrayMenuOptions;
  onAction: (item: TrayItem, action: TrayAction) => void;
}

/** One tray item: the thumb, its "Used in" line, its state line and its menu. */
export function MediaTrayItem({ item, index, total, kindIndex, uses, menu, onAction }: MediaTrayItemProps) {
  const act = (action: TrayAction) => onAction(item, action);
  // A deleted video is named under its tile, and only there.
  const removed = item.state === "removed";
  const items = trayMenuItems(item, uses, menu, act);
  const failed = item.state === "failed" || item.state === "expired";
  const canRetry = item.state === "failed" && (item.local || (item.unconfirmed && !menu.readOnly));

  return (
    <li className="flex min-w-0 flex-col gap-1" data-tray-item={item.key}>
      <MediaThumb
        kind={item.kind}
        src={item.url}
        alt={removed ? null : item.kind === "video" || item.local ? item.filename : item.alt}
        index={index}
        total={total}
        labelled={!!item.local || removed}
        size="md"
        state={item.state}
        progress={item.progress}
        featured={item.featured}
        durationSeconds={item.durationSeconds}
        statusText={item.unconfirmed ? "Upload not finished" : undefined}
        onRetry={canRetry ? () => act("retry") : undefined}
      />
      {(item.local || removed) && <p className="truncate text-xs text-ink">{item.filename?.trim() || `Video ${kindIndex}`}</p>}
      {!item.local && <p className="text-xs text-graphite">{usedInLine(uses)}</p>}
      {item.deletedLine && (
        <p className="text-xs text-graphite">{item.deletedLine.replace(/(\d+) (\w+) (\d{4})/, "$1\u00a0$2\u00a0$3")}</p>
      )}
      {failed && item.error && <p className="text-xs text-danger">{item.error}</p>}
      {item.local?.error && item.local.error !== item.error && (
        <p className="text-xs text-graphite">{item.local.error}</p>
      )}
      {item.expiresInDays !== null && <p className="text-xs text-graphite">{expiryLine(item.expiresInDays)}</p>}
      {items.length > 0 && (
        <Menu
          label={removed ? `Options for deleted video ${kindIndex}` : `Options for ${item.kind} ${kindIndex}, ${itemName(item)}`}
          items={items}
          align="start"
          className="-ml-2.5"
        />
      )}
    </li>
  );
}
