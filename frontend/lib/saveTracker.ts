"use client";

import { createContext, createElement, useContext, useEffect, useState, type ReactNode } from "react";

/**
 * One page's autosave state (kit 4.13, s22). Every autosaved field reports
 * here while it has a change that is not saved yet ("dirty"), while its save
 * runs ("saving") and when its save failed ("error"); a saved field leaves the
 * tracker and stamps the time. `SaveStatus` reads the summary, the leave
 * prompt reads `hasUnsaved`, and Approve waits for `flushAll`.
 */
export type FieldSaveStatus = "dirty" | "saving" | "error";

export interface FieldSaveState {
  status: FieldSaveStatus;
  /** Saves this field now; resolves true when it saved or had nothing to save. */
  flush: () => Promise<boolean>;
}

export type SaveSummaryStatus = "idle" | "saving" | "saved" | "error";

export interface SaveSummary {
  status: SaveSummaryStatus;
  /** When the last save finished, or null before the first. */
  savedAt: Date | null;
  /** Counts finished saves, so a new "Saved" can be told from the last one. */
  savedCount: number;
  /** True while any field has a change that is not saved (dirty, saving or failed). */
  unsaved: boolean;
  /** Counts failed saves (a failed Retry included), so each one is announced. */
  failCount: number;
}

const IDLE: SaveSummary = { status: "idle", savedAt: null, savedCount: 0, unsaved: false, failCount: 0 };

/** Why Approve, Publish now, Schedule and Retry do not run: a save failed. */
export const SAVE_FIRST = "Some changes are not saved. Retry them first.";

export class SaveTracker {
  private fields = new Map<string, FieldSaveState>();
  private listeners = new Set<() => void>();
  private savedAt: Date | null = null;
  private savedCount = 0;
  private failCount = 0;
  private summary: SaveSummary = IDLE;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSummary = (): SaveSummary => this.summary;

  /** Records a field's state; null removes it (nothing left to save). */
  set(id: string, state: FieldSaveState | null): void {
    const current = this.fields.get(id);
    if (state === null) {
      if (!current) return;
      this.fields.delete(id);
    } else {
      if (current && current.status === state.status && current.flush === state.flush) return;
      this.fields.set(id, state);
    }
    this.update();
  }

  /** Removes a field only while `flush` still owns it (a remounted field took it over otherwise). */
  release(id: string, flush: FieldSaveState["flush"]): void {
    if (this.fields.get(id)?.flush !== flush) return;
    this.fields.delete(id);
    this.update();
  }

  /**
   * A field's save failed (or it cannot be saved while it holds unsaved
   * text): it stays as "error" with its flush, and the failure is counted.
   */
  fail(id: string, flush: FieldSaveState["flush"]): void {
    this.fields.set(id, { status: "error", flush });
    this.failCount += 1;
    this.update();
  }

  /** A field's save finished: it leaves the tracker and the time is stamped. */
  markSaved(id: string, now: Date = new Date()): void {
    this.fields.delete(id);
    this.savedAt = now;
    this.savedCount += 1;
    this.update();
  }

  status(id: string): FieldSaveStatus | null {
    return this.fields.get(id)?.status ?? null;
  }

  hasUnsaved(): boolean {
    return this.fields.size > 0;
  }

  /** Saves every waiting or failed field now; true when all of them saved. */
  async flushAll(): Promise<boolean> {
    const pending = [...this.fields.values()];
    if (pending.length === 0) return true;
    const results = await Promise.all(pending.map((field) => field.flush().catch(() => false)));
    return results.every(Boolean);
  }

  /** Saves the failed fields again ("Not saved. Retry"). */
  async retryFailed(): Promise<boolean> {
    const failed = [...this.fields.values()].filter((field) => field.status === "error");
    const results = await Promise.all(failed.map((field) => field.flush().catch(() => false)));
    return results.every(Boolean);
  }

  private update(): void {
    const states = [...this.fields.values()].map((field) => field.status);
    const status: SaveSummaryStatus = states.includes("error")
      ? "error"
      : states.includes("saving")
        ? "saving"
        : this.savedCount > 0
          ? "saved"
          : "idle";
    const next: SaveSummary = {
      status,
      savedAt: this.savedAt,
      savedCount: this.savedCount,
      unsaved: this.fields.size > 0,
      failCount: this.failCount,
    };
    const prev = this.summary;
    if (
      prev.status === next.status &&
      prev.savedAt === next.savedAt &&
      prev.savedCount === next.savedCount &&
      prev.unsaved === next.unsaved &&
      prev.failCount === next.failCount
    ) {
      return;
    }
    this.summary = next;
    for (const listener of [...this.listeners]) listener();
  }
}

const SaveTrackerContext = createContext<SaveTracker | null>(null);

/**
 * The page's tracker. A component used outside a provider (a test, a page
 * without autosave) gets its own, so autosave still works there.
 */
export function useSaveTracker(): SaveTracker {
  const shared = useContext(SaveTrackerContext);
  const [own] = useState(() => new SaveTracker());
  return shared ?? own;
}

/**
 * One tracker for the page, and the browser's leave prompt while anything is
 * unsaved, saving or failed to save.
 */
export function SaveTrackerProvider({ tracker, children }: { tracker?: SaveTracker; children: ReactNode }) {
  const [own] = useState(() => new SaveTracker());
  const value = tracker ?? own;
  useLeavePrompt(value);
  return createElement(SaveTrackerContext.Provider, { value }, children);
}

/** The browser's leave prompt while the tracker holds an unsaved change. */
export function useLeavePrompt(tracker: SaveTracker): void {
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (!tracker.hasUnsaved()) return;
      event.preventDefault();
      // Older browsers show the prompt only when returnValue is set.
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [tracker]);
}
