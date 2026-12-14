"use client";

import { useEffect, useRef, useState, type HTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface TabItem<T extends string> {
  value: T;
  /** Visible name, sentence case. */
  label: string;
  /**
   * The id of the panel this tab shows. Defaults to `tabPanelId(idBase, value)`.
   * Several tabs may point at one panel (for example one panel filtered per tab).
   */
  panelId?: string;
}

export interface TabsProps<T extends string> {
  /** Accessible name of the tab list, e.g. "Campaign sections". */
  label: string;
  tabs: readonly TabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  /** Prefix for the tab and panel ids. Unique on the page. */
  idBase: string;
  /** Classes for the outer wrapper (position, margins, sticky, background). */
  className?: string;
}

/** The id of a tab button, so a panel can name it with `aria-labelledby`. */
export function tabId(idBase: string, value: string): string {
  return `${idBase}-tab-${value}`;
}

/** The default id of the panel a tab controls. */
export function tabPanelId(idBase: string, value: string): string {
  return `${idBase}-panel-${value}`;
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
    : false;
}

/**
 * Kit tabs: a controlled `role="tablist"` with roving tabindex (Arrow keys,
 * Home and End move and select). Tabs are at least 44px tall. When the list is
 * wider than its box it scrolls sideways, with a fade on each side that still
 * has tabs out of view. Panels are rendered by the caller (see `TabPanel`) and
 * stay mounted while hidden, so editor state and refs survive a switch.
 */
export function Tabs<T extends string>({ label, tabs, value, onChange, idBase, className }: TabsProps<T>) {
  const listRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef(new Map<string, HTMLButtonElement>());
  const [fade, setFade] = useState({ start: false, end: false });
  const selectedValue = tabs.some((t) => t.value === value) ? value : tabs[0]?.value;
  const tabsKey = tabs.map((t) => `${t.value}:${t.label}`).join("|");

  function updateFades() {
    const list = listRef.current;
    if (!list) return;
    const start = list.scrollLeft > 1;
    const end = list.scrollLeft + list.clientWidth < list.scrollWidth - 1;
    setFade((prev) => (prev.start === start && prev.end === end ? prev : { start, end }));
  }

  // Fades follow the list's size and its tabs; measured after paint.
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const frame = requestAnimationFrame(updateFades);
    if (typeof ResizeObserver === "undefined") return () => cancelAnimationFrame(frame);
    const observer = new ResizeObserver(() => updateFades());
    observer.observe(list);
    if (list.firstElementChild) observer.observe(list.firstElementChild);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [tabsKey]);

  // Keep the selected tab in view inside a scrolling list.
  useEffect(() => {
    const list = listRef.current;
    const tab = selectedValue ? tabRefs.current.get(selectedValue) : undefined;
    if (!list || !tab || list.scrollWidth <= list.clientWidth) return;
    const left = tab.offsetLeft;
    const right = left + tab.offsetWidth;
    let target: number | null = null;
    if (left < list.scrollLeft) target = left;
    else if (right > list.scrollLeft + list.clientWidth) target = right - list.clientWidth;
    if (target === null) return;
    list.scrollTo?.({ left: target, behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }, [selectedValue]);

  function select(next: T, focus: boolean) {
    if (next !== value) onChange(next);
    if (focus) tabRefs.current.get(next)?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const index = tabs.findIndex((t) => t.value === selectedValue);
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
    else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = tabs.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    select(tabs[nextIndex].value, true);
  }

  return (
    <div className={cn("relative", className)}>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        aria-orientation="horizontal"
        onScroll={updateFades}
        className="overflow-x-auto border-b border-ink [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        <div className="flex w-max min-w-full">
          {tabs.map((tab) => {
            const selected = tab.value === selectedValue;
            return (
              <button
                key={tab.value}
                ref={(el) => {
                  if (el) tabRefs.current.set(tab.value, el);
                  else tabRefs.current.delete(tab.value);
                }}
                type="button"
                role="tab"
                id={tabId(idBase, tab.value)}
                aria-selected={selected}
                aria-controls={tab.panelId ?? tabPanelId(idBase, tab.value)}
                tabIndex={selected ? 0 : -1}
                onClick={() => select(tab.value, false)}
                onKeyDown={handleKeyDown}
                // Inside a scrolling box an outset outline would be clipped:
                // globals.css draws a tab's focus outline inset.
                className={cn(
                  "relative min-h-11 shrink-0 whitespace-nowrap px-4 text-sm transition-colors",
                  selected ? "font-semibold text-ink" : "font-medium text-graphite hover:text-ink",
                )}
              >
                {tab.label}
                {selected && <span aria-hidden="true" className="absolute inset-x-0 bottom-0 h-[3px] bg-ink" />}
              </button>
            );
          })}
        </div>
      </div>
      {fade.start && (
        <div
          aria-hidden="true"
          data-tabs-fade="start"
          className="pointer-events-none absolute inset-y-0 left-0 w-8 bg-linear-to-r from-paper to-transparent"
        />
      )}
      {fade.end && (
        <div
          aria-hidden="true"
          data-tabs-fade="end"
          className="pointer-events-none absolute inset-y-0 right-0 w-8 bg-linear-to-l from-paper to-transparent"
        />
      )}
    </div>
  );
}

export interface TabPanelProps extends Omit<HTMLAttributes<HTMLDivElement>, "id" | "role" | "hidden"> {
  idBase: string;
  value: string;
  selected: boolean;
  children: ReactNode;
}

/**
 * A panel for one tab. It stays mounted while another tab is selected (hidden
 * with the `hidden` attribute), so its contents keep their state.
 */
export function TabPanel({ idBase, value, selected, children, ...rest }: TabPanelProps) {
  return (
    <div
      {...rest}
      role="tabpanel"
      id={tabPanelId(idBase, value)}
      aria-labelledby={tabId(idBase, value)}
      hidden={!selected}
      tabIndex={0}
    >
      {children}
    </div>
  );
}
