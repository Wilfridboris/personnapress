"use client";

import {
  cloneElement,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type FocusEvent,
  type KeyboardEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import { cn } from "@/lib/utils";

export type TooltipSide = "top" | "bottom" | "left" | "right";

export interface TooltipProps {
  /** Short supporting text. Never the only place a reason or a label lives. */
  content: ReactNode;
  /** One focusable trigger. Tooltip adds the tooltip's id to its aria-describedby. */
  children: ReactElement<{ "aria-describedby"?: string }>;
  side?: TooltipSide;
  /** Styles the bubble. */
  className?: string;
  /** Styles the wrapper around the trigger, e.g. "flex-1" to stretch inside a row. */
  wrapperClassName?: string;
  /**
   * False when the trigger's accessible name already is the tooltip text (the
   * collapsed sidebar): no aria-describedby, and the bubble is aria-hidden, so
   * the label is not announced twice. True by default.
   */
  announce?: boolean;
  /**
   * Position the bubble with `position: fixed`, measured from the trigger, so
   * it escapes a scrolling ancestor that would clip it (the collapsed sidebar
   * list). It follows scroll and resize while open. A transformed ancestor
   * still contains it. False by default.
   */
  fixed?: boolean;
}

// The bubble sits flush against the trigger (padding, not margin) so the pointer
// can move onto it without leaving the wrapper, which keeps it open (WCAG 1.4.13).
const sideClasses: Record<TooltipSide, string> = {
  top: "bottom-full left-1/2 -translate-x-1/2 pb-1.5",
  bottom: "top-full left-1/2 -translate-x-1/2 pt-1.5",
  left: "right-full top-1/2 -translate-y-1/2 pr-1.5",
  right: "left-full top-1/2 -translate-y-1/2 pl-1.5",
};

// `fixed`: the anchor point comes from the trigger's rect, the classes place the bubble on it.
const fixedSideClasses: Record<TooltipSide, string> = {
  top: "-translate-x-1/2 -translate-y-full pb-1.5",
  bottom: "-translate-x-1/2 pt-1.5",
  left: "-translate-x-full -translate-y-1/2 pr-1.5",
  right: "-translate-y-1/2 pl-1.5",
};

function anchorPoint(rect: DOMRect, side: TooltipSide): { top: number; left: number } {
  const midX = rect.left + rect.width / 2;
  const midY = rect.top + rect.height / 2;
  switch (side) {
    case "top":
      return { top: rect.top, left: midX };
    case "bottom":
      return { top: rect.bottom, left: midX };
    case "left":
      return { top: midY, left: rect.left };
    case "right":
      return { top: midY, left: rect.right };
  }
}

/**
 * Shows on hover and focus, stays while the pointer is over it, closes on Esc
 * (pressed in the trigger) and blur (kit 4.12). For collapsed sidebar labels and icon-only buttons.
 */
export function Tooltip({
  content,
  children,
  side = "top",
  className,
  wrapperClassName,
  announce = true,
  fixed = false,
}: TooltipProps) {
  const tooltipId = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const [anchor, setAnchor] = useState<{ top: number; left: number } | null>(null);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const open = (hovered || focused) && !dismissed;

  // Esc closes only the tooltip: handled here, before an enclosing Dialog's
  // document listener, which ignores events that are already defaultPrevented.
  function handleKeyDown(e: KeyboardEvent<HTMLSpanElement>) {
    if (e.key !== "Escape" || !open) return;
    e.preventDefault();
    e.stopPropagation();
    setDismissed(true);
  }

  // Open by hover alone (focus is elsewhere): Esc must still dismiss it without
  // moving the pointer (WCAG 1.4.13). Capture runs before a Dialog's listener;
  // preventDefault marks the Esc as used so the Dialog stays open.
  const hoverOnly = open && !focused;
  useEffect(() => {
    if (!hoverOnly) return;
    function onKeyDown(e: globalThis.KeyboardEvent) {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      setDismissed(true);
    }
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [hoverOnly]);

  // `fixed`: measure on open and keep following the trigger while open.
  useLayoutEffect(() => {
    if (!fixed || !open) return;
    function measure() {
      const el = wrapperRef.current;
      if (el) setAnchor(anchorPoint(el.getBoundingClientRect(), side));
    }
    measure();
    window.addEventListener("scroll", measure, true);
    window.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("scroll", measure, true);
      window.removeEventListener("resize", measure);
    };
  }, [fixed, open, side]);

  const fixedStyle: CSSProperties | undefined =
    fixed && anchor ? { top: anchor.top, left: anchor.left } : undefined;

  function handleBlur(e: FocusEvent<HTMLSpanElement>) {
    if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
    setFocused(false);
  }

  const describedBy =
    [children.props["aria-describedby"], announce ? tooltipId : undefined].filter(Boolean).join(" ") ||
    undefined;

  return (
    <span
      ref={wrapperRef}
      className={cn("relative inline-flex", wrapperClassName)}
      onMouseEnter={() => {
        setHovered(true);
        setDismissed(false);
      }}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => {
        setFocused(true);
        setDismissed(false);
      }}
      onBlur={handleBlur}
      onKeyDown={handleKeyDown}
    >
      {cloneElement(children, { "aria-describedby": describedBy })}
      <span
        id={tooltipId}
        role="tooltip"
        aria-hidden={announce ? undefined : true}
        hidden={!open}
        className={cn(
          "z-50 w-max max-w-64",
          fixed ? cn("fixed", fixedSideClasses[side]) : cn("absolute", sideClasses[side])
        )}
        style={fixedStyle}
      >
        <span
          className={cn(
            "block border border-ink bg-ink px-2 py-1 font-body text-xs text-white",
            className
          )}
        >
          {content}
        </span>
      </span>
    </span>
  );
}
