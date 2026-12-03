"use client";

import { useEffect, useRef, type CSSProperties } from "react";
import { X } from "lucide-react";
import { clsx } from "clsx";
import { useUIStore } from "@/lib/stores/useUIStore";
import {
  MODAL_CLOSE_BUTTON_CLASSES,
  MODAL_MOBILE_PANEL_CLASSES_P8,
} from "@/components/ui/Modal";
import { trapTabKey } from "@/lib/focus";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { useKeyboardOffset } from "@/hooks/useKeyboardOffset";

export function UpgradePromptModal() {
  const message = useUIStore((s) => s.upgradePromptMessage);
  const hide = useUIStore((s) => s.hideUpgradePrompt);
  const subscribeRef = useRef<HTMLButtonElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const keyboardOffset = useKeyboardOffset(Boolean(message));

  useEffect(() => {
    if (!message) return;

    const previousFocus = document.activeElement as HTMLElement | null;
    subscribeRef.current?.focus();

    // Scroll lock
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        hide();
        return;
      }
      // Shared filter skips the mobile-only close button on desktop.
      if (innerRef.current) trapTabKey(e, innerRef.current);
    }

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = prevOverflow;
      previousFocus?.focus();
    };
  }, [message, hide]);

  if (!message) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="upgrade-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
      onClick={hide}
    >
      <div
        ref={innerRef}
        className={clsx(
          "bg-[#F9F9F6] border border-[#E5E5E5] p-8 max-w-sm w-full mx-4",
          MODAL_MOBILE_PANEL_CLASSES_P8
        )}
        style={{ "--kb-offset": `${keyboardOffset}px` } as CSSProperties}
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={hide}
          aria-label="Close dialog"
          className={clsx(MODAL_CLOSE_BUTTON_CLASSES, "md:hidden absolute top-4 right-4")}
        >
          <X className="size-5" aria-hidden="true" />
        </button>
        <h2
          id="upgrade-modal-title"
          className="font-display text-xl text-[#111111] mb-3 max-md:pr-12"
        >
          Subscription required
        </h2>
        <p className="text-sm text-[#555555] mb-6">{message}</p>
        <div data-modal-actions className="flex gap-3">
          <button
            ref={subscribeRef}
            onClick={() => {
              hide();
              window.location.href = CHOOSE_PLAN_HREF;
            }}
            className="flex-1 bg-[#111111] text-white px-4 py-2.5 text-sm font-medium hover:bg-white hover:text-[#111111] border border-[#111111] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2"
          >
            Subscribe
          </button>
          <button
            onClick={hide}
            className="px-4 py-2.5 text-sm border border-[#E5E5E5] text-[#555555] hover:border-[#111111] hover:text-[#111111] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
