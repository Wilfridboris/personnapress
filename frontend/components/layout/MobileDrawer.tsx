"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { BrandLogo } from "@/components/brand/BrandMark";
import { BRAND_NAME } from "@/lib/brand";
import { useUIStore } from "@/lib/stores/useUIStore";
import { ClientSwitcher } from "./ClientSwitcher";
import { DrawerCreateButton } from "./CreateButton";
import { FooterNav, MainNav } from "./NavSections";
import {
  MOBILE_NAV_TRIGGER_ID,
  MOBILE_NAV_DRAWER_ID,
  OPEN_CLIENT_SHEET_SELECTOR,
} from "./nav-items";
import { FOCUSABLE_SELECTOR, trapTabKey } from "@/lib/focus";

export { FOCUSABLE_SELECTOR };

export function MobileDrawer() {
  const isOpen = useUIStore((s) => s.isMobileDrawerOpen);
  const close = useUIStore((s) => s.closeMobileDrawer);

  const panelRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  // Set only by explicit dismissals (X, backdrop, Esc). Closes caused by
  // navigation or by resizing past md leave focus with the new page.
  const returnFocusRef = useRef(false);

  function dismiss() {
    returnFocusRef.current = true;
    close();
  }

  // Body scroll lock while open; restores whatever value was set before.
  useEffect(() => {
    if (!isOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isOpen]);

  // The drawer is md:hidden, so close it if the viewport grows past md
  // (tablet rotation, window resize) to release the scroll lock.
  useEffect(() => {
    if (!isOpen || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(min-width: 768px)");
    if (mq.matches) {
      close();
      return;
    }
    const onChange = (e: MediaQueryListEvent) => {
      if (e.matches) close();
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [isOpen, close]);

  // Focus moves into the drawer on open and back to the hamburger after an
  // explicit dismissal.
  useEffect(() => {
    if (isOpen) {
      closeButtonRef.current?.focus();
    } else if (returnFocusRef.current) {
      returnFocusRef.current = false;
      document.getElementById(MOBILE_NAV_TRIGGER_ID)?.focus();
    }
  }, [isOpen]);

  // Esc closes; Tab cycles within the drawer.
  useEffect(() => {
    if (!isOpen) return;
    function onKey(e: KeyboardEvent) {
      const panel = panelRef.current;
      if (!panel) return;
      // The client switcher's bottom sheet is portaled to <body> and owns
      // Escape and Tab while it is open; the drawer stays open underneath.
      if (document.querySelector(OPEN_CLIENT_SHEET_SELECTOR)) return;
      if (e.key === "Escape") {
        dismiss();
        return;
      }
      trapTabKey(e, panel);
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, close]);

  return (
    <>
      <div
        aria-hidden="true"
        data-testid="mobile-drawer-backdrop"
        onClick={dismiss}
        className={cn(
          "md:hidden fixed inset-0 z-40 bg-ink/40 transition-opacity duration-300 motion-reduce:transition-none",
          isOpen ? "opacity-100" : "opacity-0 pointer-events-none"
        )}
      />
      <div
        ref={panelRef}
        id={MOBILE_NAV_DRAWER_ID}
        role="dialog"
        aria-modal="true"
        aria-label="Navigation"
        aria-hidden={isOpen ? undefined : true}
        inert={!isOpen}
        tabIndex={-1}
        className={cn(
          // right-14 leaves a 56px strip of backdrop visible and tappable.
          "md:hidden fixed inset-0 right-14 z-50 flex flex-col overscroll-contain",
          "bg-white border-r-0 rounded-none",
          "transition-transform duration-300 ease-out motion-reduce:transition-none",
          isOpen ? "translate-x-0" : "-translate-x-full"
        )}
      >
        <div className="flex items-center justify-between h-14 px-2 border-b border-border shrink-0">
          {/* Navigation, like the nav items: close and leave focus with the new page. */}
          <Link
            href="/dashboard"
            aria-label={`${BRAND_NAME} home`}
            onClick={close}
            className="flex items-center min-h-[44px] px-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
          >
            <BrandLogo markClassName="size-6" wordmarkClassName="text-lg" />
          </Link>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={dismiss}
            aria-label="Close navigation"
            className="flex items-center justify-center min-w-[44px] min-h-[44px] w-11 h-11 rounded-none text-ink hover:bg-highlighter transition-colors motion-reduce:transition-none"
          >
            <X className="w-5 h-5" aria-hidden="true" />
          </button>
        </div>
        <ClientSwitcher mobileSheet />
        <DrawerCreateButton />
        {/* The same items in the same order as the sidebar (kit section 3). */}
        <MainNav forceLabel onNavigate={close} />
        <FooterNav forceLabel onNavigate={close} className="pb-2" />
      </div>
    </>
  );
}
