"use client";

import { useCallback, useEffect, useRef } from "react";

/** Space kept between a sticky footer and the toasts above it. */
export const STICKY_FOOTER_TOAST_GAP = 16;

const TOAST_BOTTOM_VAR = "--toast-bottom";

/** Which page edge a bar covers. */
export type StickyEdge = "top" | "bottom";

/**
 * The `<html>` variable each edge sets to the total height of the bars that
 * currently cover it. The app's scroll padding in `app/globals.css` reads
 * them, so a focused element is never hidden under a sticky bar (WCAG 2.4.11).
 */
export const STICKY_EDGE_VARS: Record<StickyEdge, string> = {
  top: "--sticky-top",
  bottom: "--sticky-bottom",
};

/** Marks a registered bar, so globals.css can keep focus inside it from jumping the page. */
const BAR_ATTR = "data-sticky-bar";

interface BarEntry {
  /** Follows the bar's height. */
  resize: ResizeObserver | null;
  /** Reports whether the bar sits on its page edge (stuck or fixed). */
  position: IntersectionObserver | null;
  /**
   * The bar covers its edge now. True until the IntersectionObserver first
   * reports (it does so right away), and always where there is none.
   */
  atEdge: boolean;
}

/** Every registered bar per edge, oldest first, shared by all hook instances. */
const registries: Record<StickyEdge, Map<HTMLElement, BarEntry>> = {
  top: new Map(),
  bottom: new Map(),
};

/** Elements whose `data-sticky-bar` the hook added (and so removes again). */
const markedByHook = new WeakSet<HTMLElement>();

/** Rendered and visible: not `display: none` or `visibility: hidden`, not zero height. */
function isShown(element: HTMLElement): boolean {
  if (!element.isConnected || element.offsetHeight <= 0) return false;
  const style = getComputedStyle(element);
  return style.display !== "none" && style.visibility !== "hidden";
}

/**
 * Watches whether the bar sits on its page edge: the viewport shrunk by the
 * bar's sticky offset (its `top` or `bottom`, for example the mobile header
 * height) plus 1px. A stuck or fixed bar reaches past that line; a bar still
 * in the page flow (not stuck yet, or a static `max-md:sticky` bar on desktop)
 * or off screen does not.
 */
function observePosition(edge: StickyEdge, element: HTMLElement, entry: BarEntry): void {
  entry.position?.disconnect();
  entry.position = null;
  if (typeof IntersectionObserver === "undefined") return;
  const offset = parseFloat(getComputedStyle(element)[edge]) || 0;
  const inset = `-${Math.max(0, offset) + 1}px`;
  const observer = new IntersectionObserver(
    (records) => {
      const record = records[records.length - 1];
      const root = record.rootBounds;
      const box = record.boundingClientRect;
      entry.atEdge =
        record.isIntersecting &&
        (!root || (edge === "top" ? box.top <= root.top : box.bottom >= root.bottom));
      applyOffset(edge);
    },
    {
      rootMargin: edge === "top" ? `${inset} 0px 0px 0px` : `0px 0px ${inset} 0px`,
      threshold: [0, 1],
    }
  );
  observer.observe(element);
  entry.position = observer;
}

/**
 * The edge variable is the sum of the heights of the bars that cover the
 * edge now (shown and at the edge); removed when none does. `--toast-bottom`
 * keeps its own rule: the newest connected bottom bar's height plus 16px, so
 * toasts stay above a bar whether or not it is stuck.
 */
function applyOffset(edge: StickyEdge): void {
  const root = document.documentElement;
  let total = 0;
  let newest: HTMLElement | null = null;
  for (const [element, entry] of registries[edge]) {
    if (!element.isConnected) continue;
    newest = element;
    if (entry.atEdge && isShown(element)) total += element.offsetHeight;
  }
  const edgeVar = STICKY_EDGE_VARS[edge];
  if (total > 0) root.style.setProperty(edgeVar, `${total}px`);
  else root.style.removeProperty(edgeVar);
  if (edge !== "bottom") return;
  if (newest) root.style.setProperty(TOAST_BOTTOM_VAR, `${newest.offsetHeight + STICKY_FOOTER_TOAST_GAP}px`);
  else root.style.removeProperty(TOAST_BOTTOM_VAR);
}

/**
 * A resize can change a bar's offset (the header height is 0 from md) or show
 * and hide it (`md:hidden`): watch positions again and recompute both edges.
 */
function onWindowResize(): void {
  for (const edge of ["top", "bottom"] as const) {
    for (const [element, entry] of registries[edge]) observePosition(edge, element, entry);
    applyOffset(edge);
  }
}

let listening = false;
function updateListeners(): void {
  const any = registries.top.size + registries.bottom.size > 0;
  if (any && !listening) {
    window.addEventListener("resize", onWindowResize);
    listening = true;
  } else if (!any && listening) {
    window.removeEventListener("resize", onWindowResize);
    listening = false;
  }
}

function disconnect(entry: BarEntry): void {
  entry.resize?.disconnect();
  entry.position?.disconnect();
}

function register(edge: StickyEdge, element: HTMLElement): void {
  const registry = registries[edge];
  if (registry.has(element)) return;
  if (!element.hasAttribute(BAR_ATTR)) {
    element.setAttribute(BAR_ATTR, edge);
    markedByHook.add(element);
  }
  const entry: BarEntry = { resize: null, position: null, atEdge: true };
  if (typeof ResizeObserver !== "undefined") {
    entry.resize = new ResizeObserver(() => applyOffset(edge));
    entry.resize.observe(element);
  }
  registry.set(element, entry);
  observePosition(edge, element, entry);
  updateListeners();
  applyOffset(edge);
}

function unregister(edge: StickyEdge, element: HTMLElement): void {
  const registry = registries[edge];
  const entry = registry.get(element);
  if (!entry) return;
  disconnect(entry);
  registry.delete(element);
  if (markedByHook.has(element)) {
    element.removeAttribute(BAR_ATTR);
    markedByHook.delete(element);
  }
  updateListeners();
  applyOffset(edge);
}

/**
 * Callback ref for a bar that sticks to a page edge. While mounted, the bar
 * is marked `data-sticky-bar="top|bottom"` and counts toward `--sticky-top`
 * or `--sticky-bottom` on `<html>` whenever it covers that edge (see
 * `observePosition`), so the app's scroll padding keeps focus clear of it.
 * The values follow the bars' sizes, positions and the window size, and are
 * removed once no bar covers the edge. The same ref may move between conditionally rendered bars.
 */
export function useStickyBar(edge: StickyEdge): (element: HTMLElement | null) => void {
  /** The bar this instance has registered, or null. */
  const elementRef = useRef<HTMLElement | null>(null);
  /** The bar that last held the ref, kept across a Strict Mode effect rerun. */
  const lastElementRef = useRef<HTMLElement | null>(null);

  const release = useCallback(() => {
    if (elementRef.current) unregister(edge, elementRef.current);
    elementRef.current = null;
  }, [edge]);

  const track = useCallback(
    (element: HTMLElement) => {
      if (element === elementRef.current && registries[edge].has(element)) return;
      release();
      elementRef.current = element;
      register(edge, element);
    },
    [edge, release]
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

/**
 * Callback ref for a fixed or sticky bottom bar (publish bar, approve footer,
 * the notes page's mobile submit bar). It counts toward `--sticky-bottom`
 * while it covers the bottom edge, and sets `--toast-bottom` (its height plus
 * 16px) so toasts sit above it.
 */
export function useStickyFooter(): (element: HTMLElement | null) => void {
  return useStickyBar("bottom");
}

/** Recompute both edges now, for a layout change the hook cannot observe. */
export function refreshStickyBars(): void {
  applyOffset("top");
  applyOffset("bottom");
}

/** Test helper: forget every bar and clear the offsets. */
export function resetStickyFootersForTest(): void {
  for (const edge of ["top", "bottom"] as const) {
    for (const [element, entry] of registries[edge]) {
      disconnect(entry);
      if (markedByHook.has(element)) element.removeAttribute(BAR_ATTR);
    }
    registries[edge].clear();
    document.documentElement.style.removeProperty(STICKY_EDGE_VARS[edge]);
  }
  updateListeners();
  document.documentElement.style.removeProperty(TOAST_BOTTOM_VAR);
}
