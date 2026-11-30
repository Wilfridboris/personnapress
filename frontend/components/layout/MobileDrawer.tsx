"use client";

import { useEffect, useRef } from "react";
import { HelpCircle, Newspaper, Plug, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import { ClientSwitcher } from "./ClientSwitcher";
import { NavItem } from "./NavItem";
import {
  NAV_ITEMS,
  ACCOUNT_NAV_ITEM,
  MOBILE_NAV_TRIGGER_ID,
  MOBILE_NAV_DRAWER_ID,
} from "./nav-items";

export const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [contenteditable]:not([contenteditable="false"]), [tabindex]:not([tabindex="-1"])';

function getFocusable(panel: HTMLElement): HTMLElement[] {
  return Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (el) => !el.closest('[hidden], [inert], [aria-hidden="true"]')
  );
}

const NAV_LABEL_CLASS = "font-mono";
const SECTION_HEADING_CLASS =
  "font-heading text-xs font-bold uppercase tracking-wider text-[#111111] px-3 pt-4 pb-2";

export function MobileDrawer() {
  const isOpen = useUIStore((s) => s.isMobileDrawerOpen);
  const close = useUIStore((s) => s.closeMobileDrawer);
  const { activeClientId } = useClientStore();
  const calendarIdx = NAV_ITEMS.findIndex((item) => item.label === "Calendar");
  const clientsHref = activeClientId ? `/clients/${activeClientId}` : "/clients";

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
      if (e.key === "Escape") {
        // An open client listbox consumes Escape first.
        if (panel.querySelector('[role="listbox"]')) return;
        dismiss();
        return;
      }
      if (e.key !== "Tab") return;
      const focusable = getFocusable(panel);
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey) {
        if (active === first || !panel.contains(active)) {
          e.preventDefault();
          last.focus();
        }
      } else if (active === last || !panel.contains(active)) {
        e.preventDefault();
        first.focus();
      }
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
          "md:hidden fixed inset-0 z-40 bg-[#111111]/40 transition-opacity duration-300 motion-reduce:transition-none",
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
          "bg-[#FFFFFF] border-r-0 rounded-none",
          "transition-transform duration-300 ease-out motion-reduce:transition-none",
          isOpen ? "translate-x-0" : "-translate-x-full"
        )}
      >
        <div className="flex items-center justify-between h-14 px-2 border-b border-[#E5E5E5] shrink-0">
          <span className="font-display font-bold text-[#111111] text-lg px-2">
            PersonnaPress
          </span>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={dismiss}
            aria-label="Close navigation"
            className="flex items-center justify-center min-w-[44px] min-h-[44px] w-11 h-11 rounded-none text-[#111111] hover:bg-[#FFF1B8] transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111]"
          >
            <X className="w-5 h-5" aria-hidden="true" />
          </button>
        </div>
        <ClientSwitcher />
        <nav aria-label="Main navigation" className="flex-1 overflow-y-auto pb-2">
          <h2 className={SECTION_HEADING_CLASS}>Workspace</h2>
          {NAV_ITEMS.slice(0, calendarIdx).map((item) => (
            <NavItem
              key={item.href}
              {...item}
              href={item.href === "/clients" ? clientsHref : item.href}
              onClick={close}
              forceLabel
              labelClassName={NAV_LABEL_CLASS}
            />
          ))}
          {activeClientId && (
            <NavItem
              href="/articles"
              label="My Blog"
              icon={Newspaper}
              onClick={close}
              forceLabel
              labelClassName={NAV_LABEL_CLASS}
            />
          )}
          {activeClientId && (
            <NavItem
              href={`/clients/${activeClientId}/connections`}
              label="Connections"
              icon={Plug}
              onClick={close}
              forceLabel
              labelClassName={NAV_LABEL_CLASS}
            />
          )}
          {NAV_ITEMS.slice(calendarIdx).map((item) => (
            <NavItem
              key={item.href}
              {...item}
              href={item.href === "/clients" ? clientsHref : item.href}
              onClick={close}
              forceLabel
              labelClassName={NAV_LABEL_CLASS}
            />
          ))}
        </nav>
        <div className="border-t border-[#E5E5E5] shrink-0 pb-2">
          <h2 className={SECTION_HEADING_CLASS}>Account</h2>
          <NavItem
            href="/account/support"
            label="Help"
            icon={HelpCircle}
            onClick={close}
            forceLabel
            labelClassName={NAV_LABEL_CLASS}
          />
          <NavItem
            {...ACCOUNT_NAV_ITEM}
            onClick={close}
            forceLabel
            labelClassName={NAV_LABEL_CLASS}
          />
        </div>
      </div>
    </>
  );
}
