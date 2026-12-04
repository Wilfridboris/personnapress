"use client";

import { useCallback, useEffect, useRef } from "react";

/** Space kept between a sticky footer and the toasts above it. */
export const STICKY_FOOTER_TOAST_GAP = 16;

const TOAST_BOTTOM_VAR = "--toast-bottom";

/**
 * Every mounted bar, oldest first. Shared by all hook instances so one bar's
 * cleanup never clears the offset another bar still needs (two instances at
 * once, or a new page's bar mounting before the old page's cleanup runs).
 */
const registry = new Map<HTMLElement, ResizeObserver | null>();

/** `--toast-bottom` follows the newest live bar; removed when none is left. */
function applyOffset(): void {
  const root = document.documentElement;
  let newest: HTMLElement | null = null;
  for (const element of registry.keys()) {
    if (element.isConnected) newest = element;
  }
  if (!newest) {
    root.style.removeProperty(TOAST_BOTTOM_VAR);
    return;
  }
  root.style.setProperty(TOAST_BOTTOM_VAR, `${newest.offsetHeight + STICKY_FOOTER_TOAST_GAP}px`);
}

function register(element: HTMLElement): void {
  if (registry.has(element)) return;
  const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(applyOffset) : null;
  observer?.observe(element);
  registry.set(element, observer);
  applyOffset();
}

function unregister(element: HTMLElement): void {
  if (!registry.has(element)) return;
  registry.get(element)?.disconnect();
  registry.delete(element);
  applyOffset();
}

/**
 * Callback ref for a fixed bottom bar (publish bar, approve footer). While an
 * element holds the ref, `--toast-bottom` on `<html>` is the newest mounted
 * bar's height plus 16px, so toasts sit above it instead of covering it. The
 * variable is removed once no bar is mounted. The same ref may move between
 * conditionally rendered bars: each new element takes over.
 */
export function useStickyFooter(): (element: HTMLElement | null) => void {
  /** The bar this instance has registered, or null. */
  const elementRef = useRef<HTMLElement | null>(null);
  /** The bar that last held the ref, kept across a Strict Mode effect rerun. */
  const lastElementRef = useRef<HTMLElement | null>(null);

  const release = useCallback(() => {
    if (elementRef.current) unregister(elementRef.current);
    elementRef.current = null;
  }, []);

  const track = useCallback(
    (element: HTMLElement) => {
      if (element === elementRef.current && registry.has(element)) return;
      release();
      elementRef.current = element;
      register(element);
    },
    [release]
  );

  const ref = useCallback(
    (element: HTMLElement | null) => {
      lastElementRef.current = element;
      if (element) track(element);
      else release();
    },
    [track, release]
  );

  // Leaving the page releases the bar even if React never calls the ref with
  // null. If the effect runs again while the bar is still mounted (Strict
  // Mode), the bar registers again.
  useEffect(() => {
    const element = lastElementRef.current;
    if (element?.isConnected) track(element);
    return release;
  }, [track, release]);

  return ref;
}

/** Test helper: forget every bar and clear the offset. */
export function resetStickyFootersForTest(): void {
  for (const observer of registry.values()) observer?.disconnect();
  registry.clear();
  document.documentElement.style.removeProperty(TOAST_BOTTOM_VAR);
}
