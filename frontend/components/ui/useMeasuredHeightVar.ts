"use client";

import { useEffect, type RefObject } from "react";

/**
 * Keeps a CSS variable on `containerRef` equal to the height of the first
 * element inside it that matches `selector`: `0px` while there is none or it
 * is hidden. Follows the element's size (ResizeObserver) and its mounting and
 * unmounting (MutationObserver). Used so a scroll box's padding matches the
 * sticky bar inside it, for example a dialog's action bar or an editor
 * toolbar (WCAG 2.4.11).
 */
export function useMeasuredHeightVar(
  containerRef: RefObject<HTMLElement | null>,
  selector: string,
  varName: string,
  active = true,
): void {
  useEffect(() => {
    const container = containerRef.current;
    if (!active || !container) return;

    let target: Element | null = null;
    const resize = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => apply()) : null;

    function apply() {
      const height = target instanceof HTMLElement ? target.offsetHeight : 0;
      container!.style.setProperty(varName, `${height}px`);
    }

    function find() {
      const next = container!.querySelector(selector);
      if (next !== target) {
        if (target) resize?.unobserve(target);
        target = next;
        if (target) resize?.observe(target);
      }
      apply();
    }

    const mutations = typeof MutationObserver !== "undefined" ? new MutationObserver(find) : null;
    mutations?.observe(container, { childList: true, subtree: true });
    find();

    return () => {
      mutations?.disconnect();
      resize?.disconnect();
      container.style.removeProperty(varName);
    };
  }, [containerRef, selector, varName, active]);
}
