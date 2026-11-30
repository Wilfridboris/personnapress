"use client";

import { useEffect, useRef, ReactNode, RefObject, CSSProperties } from "react";
import { clsx } from "clsx";
import { X } from "lucide-react";
import { useKeyboardOffset } from "@/hooks/useKeyboardOffset";
import { getFocusableElements, trapTabKey } from "@/lib/focus";

interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  titleId?: string;
  descriptionId?: string;
  triggerRef?: RefObject<HTMLElement | null>;
  initialFocusRef?: RefObject<HTMLElement | null>;
  children: ReactNode;
  className?: string;
}

/**
 * Mobile full-screen dialog pattern (below md), shared by `Modal` and by
 * custom dialogs that do not use it (RevoiceButton, UpgradePromptModal).
 *
 * The panel fills the viewport, scrolls itself (`overscroll-contain`) and is
 * a flex column. `animate-fade-in-up` uses a transform, so it is disabled on
 * mobile to keep positioning relative to the viewport.
 *
 * `data-modal-actions` contract: put the attribute on the single row element
 * that holds the dialog's action buttons, inside a `Modal` panel or a panel
 * using these classes (ideally its last direct child). Below md that row
 * becomes a full-width bar, sticky to the bottom of the scrolling panel
 * (`mt-auto` pushes it down when content is short) and lifted above the
 * on-screen keyboard by the `--kb-offset` CSS variable (see
 * `useKeyboardOffset`). Its direct children stretch to equal widths. Because
 * the bar is sticky rather than viewport-fixed, a tall or wrapped bar never
 * covers content. Desktop rendering is untouched.
 */
const MOBILE_PANEL_BASE = [
  "max-md:fixed max-md:inset-0 max-md:overflow-y-auto max-md:overscroll-contain",
  "max-md:flex max-md:flex-col max-md:bg-[#FFFFFF]",
  "max-md:border-0 max-md:shadow-none max-md:max-w-none max-md:mx-0",
  "max-md:animate-none max-md:rounded-none",
  // 16px form text on mobile so iOS does not zoom on focus.
  "max-md:[&_input]:text-base max-md:[&_textarea]:text-base max-md:[&_select]:text-base",
  "max-md:[&_[data-modal-actions]]:sticky max-md:[&_[data-modal-actions]]:bottom-[var(--kb-offset,0px)]",
  "max-md:[&_[data-modal-actions]]:mt-auto max-md:[&_[data-modal-actions]]:z-10",
  // A direct-child bar always ends the column, even if markup follows it.
  "max-md:[&>[data-modal-actions]]:order-last",
  "max-md:[&_[data-modal-actions]]:border-t max-md:[&_[data-modal-actions]]:border-[#111111]",
  "max-md:[&_[data-modal-actions]]:p-4 max-md:[&_[data-modal-actions]]:bg-[#FFFFFF]",
  "max-md:[&_[data-modal-actions]]:pb-[calc(1rem+env(safe-area-inset-bottom))]",
  "max-md:[&_[data-modal-actions]]:flex max-md:[&_[data-modal-actions]]:gap-3",
  "max-md:[&_[data-modal-actions]>*]:flex-1 max-md:[&_[data-modal-actions]>*]:justify-center",
].join(" ");

/** For panels with `p-6` (the shared `Modal`): the bar bleeds to the edges. */
export const MODAL_MOBILE_PANEL_CLASSES = [
  MOBILE_PANEL_BASE,
  "max-md:[&_[data-modal-actions]]:-mx-6 max-md:[&_[data-modal-actions]]:-mb-6",
].join(" ");

/** For panels with `p-8` (RevoiceButton, UpgradePromptModal). */
export const MODAL_MOBILE_PANEL_CLASSES_P8 = [
  MOBILE_PANEL_BASE,
  "max-md:[&_[data-modal-actions]]:-mx-8 max-md:[&_[data-modal-actions]]:-mb-8",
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

export function Modal({
  isOpen,
  onClose,
  title,
  titleId = "modal-title",
  descriptionId,
  triggerRef,
  initialFocusRef,
  children,
  className,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  const prevIsOpenRef = useRef(false);
  const keyboardOffset = useKeyboardOffset(isOpen);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // Lock page scroll behind the open dialog; restore the previous value.
  useEffect(() => {
    if (!isOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;

    const el = panelRef.current;
    if (!el) return;

    if (initialFocusRef?.current) {
      initialFocusRef.current.focus();
    } else {
      getVisibleFocusable(el)[0]?.focus();
    }

    const trap = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onCloseRef.current();
        return;
      }
      trapTabKey(e, el);
    };

    document.addEventListener("keydown", trap);
    return () => document.removeEventListener("keydown", trap);
  }, [isOpen, initialFocusRef]);

  // Return focus to trigger only when closing (not on initial mount)
  useEffect(() => {
    if (prevIsOpenRef.current && !isOpen && triggerRef?.current) {
      triggerRef.current.focus();
    }
    prevIsOpenRef.current = isOpen;
  }, [isOpen, triggerRef]);

  if (!isOpen) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      className="fixed inset-0 z-50 flex items-center justify-center"
    >
      {/* Backdrop */}
      <div
        className="absolute inset-0 bg-ink/40"
        onClick={() => onCloseRef.current()}
        aria-hidden="true"
      />

      {/* Panel */}
      <div
        ref={panelRef}
        className={clsx(
          "relative z-10 bg-paper border border-ink shadow-brutal",
          "w-full max-w-lg mx-4 p-6",
          "animate-fade-in-up",
          className,
          MODAL_MOBILE_PANEL_CLASSES
        )}
        style={{ "--kb-offset": `${keyboardOffset}px` } as CSSProperties}
      >
        <div className="flex items-start justify-between mb-4 gap-4">
          <h2 id={titleId} className="font-heading text-xl font-bold text-ink">
            {title}
          </h2>
          <button
            type="button"
            onClick={() => onCloseRef.current()}
            className={MODAL_CLOSE_BUTTON_CLASSES}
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
