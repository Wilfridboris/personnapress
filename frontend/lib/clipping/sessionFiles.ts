/**
 * Recording files selected in this browser tab (Story 31.12).
 *
 * The long recording never leaves the browser (D-2) and its bytes are never
 * persisted: the `File` lives in this module's memory only, keyed by
 * recording id, so moving from the library to a recording page (client-side
 * navigation) does not ask for the file again. A page reload empties it.
 * Where the browser allows, `fileHandles.ts` remembers the file's handle
 * (the handle only, never the bytes) so the file can be reopened with one
 * click; otherwise the recording page asks for the file again and matches it
 * by fingerprint.
 */

import { useSyncExternalStore } from "react";

const files = new Map<string, File>();
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

/** Remember the file for a recording in this tab (replaces an earlier one). */
export function setSessionFile(recordingId: string, file: File): void {
  if (files.get(recordingId) === file) return;
  files.set(recordingId, file);
  emit();
}

export function getSessionFile(recordingId: string): File | null {
  return files.get(recordingId) ?? null;
}

/** Forget a recording's file (after the recording is deleted). */
export function clearSessionFile(recordingId: string): void {
  if (files.delete(recordingId)) emit();
}

export function subscribeSessionFiles(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The file selected for `recordingId` in this tab, or null; re-renders when it changes. */
export function useSessionFile(recordingId: string): File | null {
  return useSyncExternalStore(
    subscribeSessionFiles,
    () => getSessionFile(recordingId),
    () => null,
  );
}
