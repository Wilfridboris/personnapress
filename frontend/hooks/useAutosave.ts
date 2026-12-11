"use client";

import { useCallback, useEffect, useRef } from "react";
import { useSaveTracker, type SaveTracker } from "@/lib/saveTracker";

/** Kit 4.13: a save starts 800 ms after typing stops. */
export const AUTOSAVE_DELAY_MS = 800;

export interface UseAutosaveOptions {
  /** Unique on the page, for example "feed-linkedin". */
  id: string;
  /** True while the field holds a change that is not saved. */
  dirty: boolean;
  /**
   * Changes with every edit (the edited value itself works), so each edit
   * restarts the wait. Compared with Object.is.
   */
  version: unknown;
  /**
   * Saves the field's latest value. Resolves false (or throws) when the save
   * was refused; the field then shows "Not saved" until saved again.
   */
  save: () => Promise<boolean | void>;
  /** False while the field cannot be saved (read-only, still loading). */
  enabled?: boolean;
  delay?: number;
  /** The page's tracker; defaults to the nearest `SaveTrackerProvider`. */
  tracker?: SaveTracker;
}

export interface AutosaveHandle {
  /** Saves now (blur, before Approve). True when saved or nothing was waiting. */
  flush: () => Promise<boolean>;
}

/**
 * Autosave for one field (kit 4.13, s22): waits 800 ms after the last edit,
 * then saves; `flush` saves at once (blur). One save runs at a time; an edit
 * made while it runs is saved after it. A refused save stays in the tracker
 * as "error" until the next edit or Retry saves it, and so does unsaved text
 * in a field that turned read-only.
 */
export function useAutosave({
  id,
  dirty,
  version,
  save,
  enabled = true,
  delay = AUTOSAVE_DELAY_MS,
  tracker: trackerOption,
}: UseAutosaveOptions): AutosaveHandle {
  const pageTracker = useSaveTracker();
  const tracker = trackerOption ?? pageTracker;

  // The latest props, read by a save that started on an earlier render.
  const latest = useRef({ dirty, version, save, enabled });
  useEffect(() => {
    latest.current = { dirty, version, save, enabled };
  });

  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const running = useRef<Promise<boolean> | null>(null);
  // The value whose save was refused: it stays "Not saved" until it changes.
  const failed = useRef<{ version: unknown } | null>(null);
  const flushRef = useRef<() => Promise<boolean>>(() => Promise.resolve(true));

  const clearTimer = () => {
    if (timer.current !== null) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  };

  const runSave = useCallback(async (): Promise<boolean> => {
    clearTimer();
    // One save at a time: wait for the running one, then save what is left.
    while (running.current) await running.current;
    const { dirty: isDirty, enabled: canSave, save: doSave, version: startVersion } = latest.current;
    const flush = flushRef.current;
    if (!isDirty) {
      tracker.set(id, null);
      return true;
    }
    // A field that cannot be saved now (read-only, published) still holds
    // the text: it stays "Not saved" so the leave prompt and Approve see it.
    if (!canSave) {
      tracker.fail(id, flush);
      return false;
    }
    tracker.set(id, { status: "saving", flush });
    const attempt = (async () => {
      try {
        const result = await doSave();
        return result !== false;
      } catch {
        return false;
      }
    })();
    running.current = attempt;
    const ok = await attempt;
    running.current = null;
    if (!ok) {
      failed.current = { version: startVersion };
      tracker.fail(id, flush);
      return false;
    }
    failed.current = null;
    tracker.markSaved(id);
    // An edit made while the save ran is still waiting.
    if (!Object.is(latest.current.version, startVersion) && latest.current.dirty) {
      tracker.set(id, { status: "dirty", flush });
    }
    return true;
  }, [tracker, id]);

  useEffect(() => {
    flushRef.current = runSave;
  }, [runSave]);

  // Each edit restarts the wait. A failed field keeps its "error" until the
  // next edit, which schedules a new save.
  useEffect(() => {
    if (!dirty) {
      clearTimer();
      failed.current = null;
      // A save still running reports its own result.
      if (!running.current) tracker.set(id, null);
      return;
    }
    // Turned read-only (published, retrying) while it holds unsaved text:
    // kept as "Not saved" instead of dropped.
    if (!enabled) {
      clearTimer();
      if (!running.current && tracker.status(id) !== "error") tracker.fail(id, runSave);
      return;
    }
    // A refused value waits for Retry or the next edit, not for a timer.
    if (failed.current && Object.is(failed.current.version, version)) return;
    if (!running.current) tracker.set(id, { status: "dirty", flush: runSave });
    clearTimer();
    timer.current = setTimeout(() => {
      timer.current = null;
      void runSave();
    }, delay);
    return clearTimer;
  }, [dirty, version, enabled, delay, runSave, tracker, id]);

  // Leaving the page section (unmount) saves what is waiting, then forgets it.
  useEffect(
    () => () => {
      clearTimer();
      if (latest.current.enabled && latest.current.dirty) {
        void runSave().finally(() => tracker.release(id, runSave));
      } else {
        tracker.release(id, runSave);
      }
    },
    [runSave, tracker, id],
  );

  return { flush: runSave };
}
