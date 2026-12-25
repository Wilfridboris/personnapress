"use client";

import { useEffect, useId, useLayoutEffect, useRef, type CSSProperties, type ReactNode, type RefObject } from "react";
import { clsx } from "clsx";
import { X } from "lucide-react";
import { useKeyboardOffset } from "@/hooks/useKeyboardOffset";
import { useMeasuredHeightVar } from "./useMeasuredHeightVar";
import { getFocusableElements, trapTabKey } from "@/lib/focus";

export type DialogSize = "sm" | "md" | "lg";
export type DialogVariant = "dialog" | "sheet";

export interface DialogProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  titleId?: string;
  descriptionId?: string;
  /**
   * Where focus goes when the dialog closes. Optional: without it, focus goes
   * back to the element that had focus when the dialog opened.
   */
  triggerRef?: RefObject<HTMLElement | null>;
  /** Element focused when the dialog opens; the first focusable element by default. */
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** `sm` 400px, `md` 512px (default), `lg` 720px. A sheet uses it as its width. */
  size?: DialogSize;
  /** `dialog` is centred; `sheet` fills the height on the right on desktop. Both are full screen below md. */
  variant?: DialogVariant;
  /**
   * False blocks Esc, backdrop and the close button (shown disabled), for
   * example while a confirmed action is running. True by default.
   */
  dismissible?: boolean;
  /**
   * False when the dialog closes because the user chose to go somewhere (a
   * link inside it): focus is left for the next page instead of going back
   * to the opener. Read when the dialog closes; Esc and the close button
   * normally run with it true. True by default.
   */
  returnFocus?: boolean;
  /** Paints above toasts (z-[80] over their z-[70]), e.g. the client switcher sheet. */
  aboveToasts?: boolean;
  children: ReactNode;
  className?: string;
}

/**
 * Mobile full-screen dialog pattern (below md), shared by `Dialog` and by the
 * drawers and sheets that do not use it yet (WeekGrid).
 *
 * The panel fills the viewport, scrolls itself (`overscroll-contain`) and is
 * a flex column. The open animation uses a transform, so it is disabled on
 * mobile to keep positioning relative to the viewport.
 *
 * `data-modal-actions` contract: put the attribute on the single row element
 * that holds the dialog's action buttons, inside a `Dialog` panel or a panel
 * using these classes (ideally its last direct child). Below md that row
 * becomes a full-width bar, sticky to the bottom of the scrolling panel
 * (`mt-auto` pushes it down when content is short) and lifted above the
 * on-screen keyboard by the `--kb-offset` CSS variable (see
 * `useKeyboardOffset`). Its direct children stretch to equal widths. Because
 * the bar is sticky rather than viewport-fixed, a tall or wrapped bar never
 * covers content, and the panel's bottom scroll padding keeps a focused field
 * clear of it. Desktop rendering is untouched.
 */
const MOBILE_PANEL_BASE = [
  "max-md:fixed max-md:inset-0 max-md:overflow-y-auto max-md:overscroll-contain",
  "max-md:flex max-md:flex-col max-md:bg-[#FFFFFF]",
  "max-md:border-0 max-md:shadow-none max-md:max-w-none max-md:mx-0",
  "max-md:animate-none max-md:rounded-none",
  // 16px form text on mobile so iOS does not zoom on focus.
  "max-md:[&_input]:text-base max-md:[&_textarea]:text-base max-md:[&_select]:text-base",
  "max-md:[&_[data-modal-actions]]:sticky",
  // A field focused under the sticky action bar scrolls clear of it (WCAG 2.4.11).
  // --modal-actions-height is the bar's measured height (Dialog measures it;
  // a panel that does not leaves it at 0).
  "max-md:scroll-pb-[calc(var(--kb-offset,0px)+var(--modal-actions-height,0px)+0.5rem)]",
  "max-md:[&_[data-modal-actions]]:mt-auto max-md:[&_[data-modal-actions]]:z-10",
  // A direct-child bar always ends the column, even if markup follows it.
  "max-md:[&>[data-modal-actions]]:order-last",
  "max-md:[&_[data-modal-actions]]:border-t max-md:[&_[data-modal-actions]]:border-[#111111]",
  "max-md:[&_[data-modal-actions]]:p-4 max-md:[&_[data-modal-actions]]:bg-[#FFFFFF]",
  "max-md:[&_[data-modal-actions]]:pb-[calc(1rem+env(safe-area-inset-bottom))]",
  "max-md:[&_[data-modal-actions]]:flex max-md:[&_[data-modal-actions]]:gap-3",
  "max-md:[&_[data-modal-actions]>*]:flex-1 max-md:[&_[data-modal-actions]>*]:justify-center",
].join(" ");

/** The panel variable holding the measured height of its `[data-modal-actions]` bar. */
export const MODAL_ACTIONS_HEIGHT_VAR = "--modal-actions-height";

/**
 * For panels with `p-6` (the shared `Dialog`): the bar bleeds to the edges.
 * `bottom` counts from inside the panel's padding, so it takes the 1.5rem off
 * again; without that, scrolled content shows in a gap below the bar.
 */
export const MODAL_MOBILE_PANEL_CLASSES = [
  MOBILE_PANEL_BASE,
  "max-md:[&_[data-modal-actions]]:-mx-6 max-md:[&_[data-modal-actions]]:-mb-6",
  "max-md:[&_[data-modal-actions]]:bottom-[calc(var(--kb-offset,0px)-1.5rem)]",
].join(" ");

/**
 * Focusable elements of `root` that can actually take focus right now (the
 * shared focus-trap filter from `lib/focus`): skips `display: none` elements
 * such as a `md:hidden` close button on desktop, and anything inside a
 * `[hidden]`, `[inert]` or `aria-hidden` ancestor.
 */
export const getVisibleFocusable = getFocusableElements;

/** Close glyph: 44px target on mobile, same compact footprint on desktop. */
export const MODAL_CLOSE_BUTTON_CLASSES = [
  "shrink-0 inline-flex items-center justify-center rounded-none",
  "text-graphite hover:text-ink transition-colors motion-reduce:transition-none",
  "max-md:min-h-[44px] max-md:min-w-[44px] max-md:-mr-2 max-md:-mt-2",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink",
].join(" ");

const SIZE_CLASSES: Record<DialogSize, string> = {
  sm: "max-w-[400px]",
  md: "max-w-lg",
  lg: "max-w-[720px]",
};

// ── Open dialog stack ────────────────────────────────────────────────────────
// Only the top dialog handles Esc and Tab, so a ConfirmDialog opened over a
// Dialog closes alone. Scroll is locked while any dialog is open and restored
// when the last one closes, whatever order they close in.

const dialogStack: symbol[] = [];
const handledEvents = new WeakSet<Event>();
let savedBodyOverflow = "";

function pushDialog(token: symbol) {
  if (dialogStack.length === 0) {
    savedBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  }
  dialogStack.push(token);
}

function removeDialog(token: symbol) {
  const index = dialogStack.indexOf(token);
  if (index === -1) return;
  dialogStack.splice(index, 1);
  if (dialogStack.length === 0) {
    document.body.style.overflow = savedBodyOverflow;
  }
}

function isTopDialog(token: symbol) {
  return dialogStack[dialogStack.length - 1] === token;
}

// Recent focus targets, newest first. When a field inside the panel takes
// focus during the commit (`autoFocus`), the opener is the newest one outside.
const FOCUS_HISTORY_LIMIT = 5;
let focusHistory: HTMLElement[] = [];
if (typeof document !== "undefined") {
  document.addEventListener(
    "focusin",
    (e) => {
      const target = e.target;
      if (!(target instanceof HTMLElement)) return;
      // Drop detached entries so removed nodes are not kept alive.
      focusHistory = [
        target,
        ...focusHistory.filter((el) => el !== target && el.isConnected),
      ].slice(0, FOCUS_HISTORY_LIMIT);
    },
    true
  );
}

function findOpener(panel: HTMLElement | null): HTMLElement | null {
  const active = document.activeElement as HTMLElement | null;
  if (!panel || !active || !panel.contains(active)) return active;
  focusHistory = focusHistory.filter((el) => el.isConnected);
  return focusHistory.find((el) => !panel.contains(el)) ?? null;
}

function nothingFocused() {
  const active = document.activeElement;
  return !active || active === document.body;
}

/** Hidden from the user: itself or an ancestor is aria-hidden, inert or hidden. */
function isHiddenByTree(el: Element): boolean {
  return el.closest('[aria-hidden="true"], [inert], [hidden]') !== null;
}

function matchesModal(el: Element): boolean {
  try {
    return el.matches(":modal");
  } catch {
    // Environments without the :modal selector.
    return false;
  }
}

/**
 * True while a modal dialog is open: an element marked aria-modal that no
 * ancestor hides, or a native dialog opened with showModal(). The mobile
 * drawer and the client sheet stay in the DOM when closed, marked aria-hidden
 * and inert, so those do not count. PageHeader uses this to leave focus in an
 * open dialog.
 */
export function isModalOpen(): boolean {
  for (const el of document.querySelectorAll('[aria-modal="true"]')) {
    if (!isHiddenByTree(el)) return true;
  }
  for (const el of document.querySelectorAll("dialog[open]")) {
    if (matchesModal(el)) return true;
  }
  return false;
}

/** Last resort when the opener is gone: the page heading, so focus is not lost on body. */
function focusH1IfNothingFocused() {
  if (!nothingFocused()) return;
  const h1 = document.querySelector<HTMLElement>("h1");
  if (!h1) return;
  // A heading is not focusable on its own.
  if (!h1.hasAttribute("tabindex")) h1.setAttribute("tabindex", "-1");
  h1.focus();
}

export function Dialog({
  isOpen,
  onClose,
  title,
  titleId,
  descriptionId,
  triggerRef,
  initialFocusRef,
  size = "md",
  variant = "dialog",
  dismissible = true,
  returnFocus = true,
  aboveToasts = false,
  children,
  className,
}: DialogProps) {
  const autoId = useId();
  const resolvedTitleId = titleId ?? `dialog-title-${autoId}`;
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  const triggerRefRef = useRef(triggerRef);
  const returnFocusRef = useRef(returnFocus);
  // A layout effect, so the value set in the same update that closes the
  // dialog is seen by the focus-return cleanup (passive cleanups run later).
  useLayoutEffect(() => {
    returnFocusRef.current = returnFocus;
  });
  const initialFocusRefRef = useRef(initialFocusRef);
  const dismissibleRef = useRef(dismissible);
  const keyboardOffset = useKeyboardOffset(isOpen);
  // The mobile action bar's height, for the panel's bottom scroll padding.
  useMeasuredHeightVar(panelRef, "[data-modal-actions]", MODAL_ACTIONS_HEIGHT_VAR, isOpen);

  useEffect(() => {
    onCloseRef.current = onClose;
    triggerRefRef.current = triggerRef;
    initialFocusRefRef.current = initialFocusRef;
    dismissibleRef.current = dismissible;
  });

  const requestClose = () => {
    if (dismissibleRef.current) onCloseRef.current();
  };

  // Focus return. Declared before the initial-focus effect: on open it records
  // the opener before focus moves into the panel. StrictMode's
  // cleanup-then-setup records it again, and React runs every cleanup before
  // any setup, so a dialog closing as another opens hands focus over cleanly.
  useEffect(() => {
    if (!isOpen) return;
    const panel = panelRef.current;
    const opener = findOpener(panel);
    return () => {
      // Closed to go somewhere else: the next page places focus.
      if (!returnFocusRef.current) return;
      const active = document.activeElement;
      // The caller already moved focus somewhere else (an editor, a field).
      if (active && active !== document.body && !panel?.contains(active)) return;
      const target = [triggerRefRef.current?.current, opener].find(
        (el): el is HTMLElement => !!el && el.isConnected && el !== document.body
      );
      if (target) target.focus();
      else queueMicrotask(focusH1IfNothingFocused);
    };
  }, [isOpen]);

  // Stack membership and scroll lock.
  useEffect(() => {
    if (!isOpen) return;
    const token = Symbol("dialog");
    pushDialog(token);

    const onKeyDown = (e: KeyboardEvent) => {
      if (handledEvents.has(e) || !isTopDialog(token)) return;
      const panel = panelRef.current;
      if (e.key === "Escape") {
        // Something inside (an open menu, an editor) already used this Esc.
        if (e.defaultPrevented) return;
        handledEvents.add(e);
        if (dismissibleRef.current) onCloseRef.current();
        return;
      }
      if (panel && trapTabKey(e, panel)) handledEvents.add(e);
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      removeDialog(token);
    };
  }, [isOpen]);

  // Initial focus: the caller's element, else the first focusable one.
  useEffect(() => {
    if (!isOpen) return;
    const panel = panelRef.current;
    if (!panel) return;
    initialFocusRefRef.current?.current?.focus();
    if (!panel.contains(document.activeElement)) {
      getVisibleFocusable(panel)[0]?.focus();
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const isSheet = variant === "sheet";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={resolvedTitleId}
      aria-describedby={descriptionId}
      className={clsx(
        "fixed inset-0 flex",
        aboveToasts ? "z-[80]" : "z-50",
        isSheet ? "items-stretch justify-end" : "items-center justify-center"
      )}
    >
      {/* Backdrop */}
      <div
        className="absolute inset-0 bg-ink/40"
        onClick={requestClose}
        aria-hidden="true"
      />

      {/* Panel */}
      <div
        ref={panelRef}
        data-dialog-panel=""
        className={clsx(
          "relative z-10 bg-paper w-full p-6",
          SIZE_CLASSES[size],
          isSheet
            ? "h-full overflow-y-auto border-l border-ink animate-slide-in-right"
            : "border border-ink shadow-brutal mx-4 animate-fade-in-up",
          className,
          MODAL_MOBILE_PANEL_CLASSES
        )}
        style={
          {
            "--kb-offset": `${keyboardOffset}px`,
            // 150 ms open; the reduced-motion rule in globals.css still wins (!important).
            animationDuration: "150ms",
          } as CSSProperties
        }
      >
        <div className="flex items-start justify-between mb-4 gap-4">
          <h2 id={resolvedTitleId} className="min-w-0 font-display text-xl font-bold text-ink [overflow-wrap:anywhere]">
            {title}
          </h2>
          <button
            type="button"
            onClick={requestClose}
            disabled={!dismissible}
            className={clsx(MODAL_CLOSE_BUTTON_CLASSES, "disabled:opacity-40 disabled:cursor-not-allowed")}
            aria-label="Close dialog"
          >
            <X className="size-5" aria-hidden="true" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
