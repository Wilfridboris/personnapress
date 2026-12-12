"use client";

import { useState, useRef, useEffect, useId, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import { ChevronDown, Check, LayoutList, Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { allowanceUsageLine } from "@/lib/plans/blocked";
import { usePlanBlockedReason } from "@/hooks/useSubscription";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useIsMobile } from "@/hooks/useIsMobile";
import { Dialog } from "@/components/ui/Dialog";
import { getFocusableElements } from "@/lib/focus";

// Top-level routes that are safe to stay on as-is when switching clients.
const SAFE_BASES = new Set(["/dashboard", "/articles", "/campaigns", "/calendar", "/clients", "/roadmap"]);
// Routes where a deep path (e.g. /campaigns/[id]) should collapse to the list on switch.
const COLLAPSE_TO_PARENT = new Set(["articles", "campaigns", "roadmap"]);

function getTargetPath(pathname: string, newClientId: string): string {
  const segments = pathname.split("/").filter(Boolean);
  const [first, second, third] = segments;

  if (!first) return "/dashboard";

  // /clients/[id] or /clients/[id]/connections|voice → swap in the new client ID.
  if (first === "clients" && second && second !== "new") {
    return third ? `/clients/${newClientId}/${third}` : `/clients/${newClientId}`;
  }

  // Creation forms are not client-specific — stay on the same path.
  if (second === "new" && !third) return `/${first}/new`;

  // /campaigns/[id] or /articles/[id] → the item belongs to the old client, go to the list.
  if (COLLAPSE_TO_PARENT.has(first) && second) return `/${first}`;

  const base = `/${first}`;
  return SAFE_BASES.has(base) ? base : "/dashboard";
}

interface ClientSwitcherProps {
  /**
   * Below md, render the menu in a kit `Dialog` sheet. Only the mobile drawer
   * opts in; the CSS-hidden sidebar instance never mounts a sheet.
   */
  mobileSheet?: boolean;
}

const MENU_ITEM_SELECTOR = '[role="menuitemradio"], [role="menuitem"]';

const ITEM_CLASSES = [
  "flex items-center gap-2 w-full min-h-[44px] py-2 px-3 text-left text-[0.9375rem] border-l-2 rounded-none",
  "transition-colors duration-150 motion-reduce:transition-none",
  // Focus is an inset ink outline, so it stays visible on the checked (highlighter) row.
  "focus:outline-2 focus:outline-solid focus:-outline-offset-2 focus:outline-ink",
].join(" ");

/**
 * The client switcher (kit 4.4 and section 7): a `menu` of clients as
 * `menuitemradio`, then "All clients" (when there is a Client) and "New
 * client" or, at the client limit, a "See plans" row; the foot row carries the
 * Clients usage ("2 of 5 Clients used.") and, on a blocked plan, a disabled
 * "New client" with the reason. Up, Down, Home and End move focus and wrap; Enter and Space choose;
 * Esc closes and returns focus to the trigger. Below md (drawer instance) the
 * menu sits in a kit `Dialog` sheet above toasts, marked `data-client-sheet`
 * so the drawer's own focus trap steps aside.
 */
export function ClientSwitcher({ mobileSheet = false }: ClientSwitcherProps = {}) {
  const router = useRouter();
  const pathname = usePathname();
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const sheetMode = mobileSheet && isMobile;
  const menuId = useId();
  // Which item takes focus on open: ArrowUp on the trigger opens on the last.
  const openFocusRef = useRef<"checked" | "last">("checked");

  // Never carry open state across a breakpoint crossing or a navigation
  // (state adjusted during render rather than in an effect).
  const [openContext, setOpenContext] = useState({ isMobile, pathname });
  if (openContext.isMobile !== isMobile || openContext.pathname !== pathname) {
    setOpenContext({ isMobile, pathname });
    setIsOpen(false);
  }

  const clients = useClientStore((s) => s.clients);
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const planAtLimit = useClientStore((s) => s.planAtLimit);
  const clientLimit = useClientStore((s) => s.clientLimit);
  const setActiveClientId = useClientStore((s) => s.setActiveClientId);
  // A trial that ended, a payment due or a canceled plan cannot add a Client (s37).
  const planBlocked = usePlanBlockedReason();
  // "2 of 5 Clients used." whenever a limit applies, not only at the limit.
  const clientUsage = isInitialized
    ? allowanceUsageLine(clients.length, clientLimit > 0 ? clientLimit : null, "Clients", "")
    : null;
  const footLabelId = `${menuId}-foot-label`;
  const footDescId = `${menuId}-foot-desc`;

  const activeClient = clients.find((c) => c.id === activeClientId);
  const initial = activeClient ? activeClient.name[0].toUpperCase() : "C";

  // Dropdown only: outside press and Esc close it. The sheet is a Dialog,
  // which handles its own backdrop, Esc and focus return.
  useEffect(() => {
    if (!isOpen || sheetMode) return;

    function handleMouseDown(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setIsOpen(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener("mousedown", handleMouseDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, sheetMode]);

  // On open, focus the checked client (or the first item), and again when the
  // client list arrives or changes while focus is not yet inside the menu.
  useEffect(() => {
    if (!isOpen) return;
    const menu = menuRef.current;
    if (!menu || menu.contains(document.activeElement)) return;
    const items = menu.querySelectorAll<HTMLElement>(MENU_ITEM_SELECTOR);
    const target =
      openFocusRef.current === "last"
        ? items[items.length - 1]
        : (menu.querySelector<HTMLElement>('[role="menuitemradio"][aria-checked="true"]') ?? items[0]);
    openFocusRef.current = "checked";
    target?.focus();
  }, [isOpen, sheetMode, clients.length]);

  function closeMenu() {
    setIsOpen(false);
    // The Dialog returns focus itself; the dropdown unmounts its items.
    if (!sheetMode) triggerRef.current?.focus();
  }

  function selectClient(id: string) {
    setActiveClientId(id);
    closeMenu();
    router.push(getTargetPath(pathname, id));
  }

  /** Closes the dropdown and moves focus to the element after (or before) the trigger. */
  function tabOutOfMenu(backwards: boolean) {
    const trigger = triggerRef.current;
    const menu = menuRef.current;
    setIsOpen(false);
    if (!trigger) return;
    const order = getFocusableElements(document.body).filter((el) => !menu?.contains(el));
    const index = order.indexOf(trigger);
    const next = index === -1 ? undefined : order[index + (backwards ? -1 : 1)];
    (next ?? trigger).focus();
  }

  function handleTriggerKeyDown(e: ReactKeyboardEvent<HTMLButtonElement>) {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !isOpen) {
      e.preventDefault();
      openFocusRef.current = e.key === "ArrowUp" ? "last" : "checked";
      setIsOpen(true);
    }
  }

  function handleMenuKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    const menu = menuRef.current;
    if (!menu) return;
    const items = Array.from(menu.querySelectorAll<HTMLElement>(MENU_ITEM_SELECTOR));
    if (items.length === 0) return;
    const index = items.indexOf(document.activeElement as HTMLElement);
    let next: HTMLElement | undefined;
    switch (e.key) {
      case "ArrowDown":
        next = items[(index + 1) % items.length];
        break;
      case "ArrowUp":
        next = items[index <= 0 ? items.length - 1 : index - 1];
        break;
      case "Home":
        next = items[0];
        break;
      case "End":
        next = items[items.length - 1];
        break;
      case " ":
        // Buttons choose on Space natively; links do not.
        if (document.activeElement instanceof HTMLAnchorElement) {
          e.preventDefault();
          document.activeElement.click();
        }
        return;
      case "Tab":
        // The sheet keeps its Dialog trap. The dropdown closes (menu pattern)
        // and focus moves on from the trigger, never onto <body>.
        if (sheetMode) return;
        e.preventDefault();
        tabOutOfMenu(e.shiftKey);
        return;
      default:
        return;
    }
    e.preventDefault();
    next?.focus();
  }

  const menu = (
    <div
      ref={menuRef}
      id={menuId}
      role="menu"
      aria-label="Clients"
      onKeyDown={handleMenuKeyDown}
      className={cn(
        sheetMode
          ? "-mx-6 border-t border-border"
          : "absolute top-full left-0 z-50 w-60 bg-paper border border-ink shadow-brutal py-1"
      )}
    >
      {clients.map((client) => {
        const isActive = client.id === activeClientId;
        return (
          <button
            key={client.id}
            type="button"
            role="menuitemradio"
            aria-checked={isActive}
            tabIndex={-1}
            onClick={() => selectClient(client.id)}
            className={cn(
              ITEM_CLASSES,
              sheetMode && "px-6 text-base",
              isActive
                ? "bg-highlighter text-ink border-ink"
                : "border-transparent text-graphite hover:bg-highlighter hover:text-ink"
            )}
          >
            <Check
              className={cn("size-4 shrink-0", isActive ? "opacity-100" : "opacity-0")}
              aria-hidden="true"
            />
            <span className="truncate">{client.name}</span>
          </button>
        );
      })}
      {clients.length > 0 && <div role="separator" className="my-1 border-t border-border" />}
      {clients.length > 0 && (
        <Link
          href="/clients"
          role="menuitem"
          tabIndex={-1}
          onClick={closeMenu}
          className={cn(
            ITEM_CLASSES,
            sheetMode && "px-6 text-base",
            "border-transparent text-graphite hover:bg-highlighter hover:text-ink"
          )}
        >
          <LayoutList className="size-4 shrink-0" aria-hidden="true" />
          <span>All clients</span>
        </Link>
      )}
      {planBlocked ? (
        <button
          type="button"
          role="menuitem"
          tabIndex={-1}
          aria-disabled="true"
          aria-labelledby={footLabelId}
          aria-describedby={footDescId}
          className={cn(ITEM_CLASSES, sheetMode && "px-6 text-base", "border-transparent cursor-not-allowed")}
        >
          <Plus className="size-4 shrink-0 self-start mt-0.5 text-graphite" aria-hidden="true" />
          <span className="flex flex-col">
            <span id={footLabelId} className="text-graphite">
              New client
            </span>
            <span id={footDescId} className="text-sm text-ink">
              <span className="block">{planBlocked}</span>
              {clientUsage && " "}
              {clientUsage && <span className="block text-graphite">{clientUsage}</span>}
            </span>
          </span>
        </button>
      ) : planAtLimit ? (
        <Link
          href={CHOOSE_PLAN_HREF}
          role="menuitem"
          tabIndex={-1}
          onClick={closeMenu}
          aria-labelledby={footLabelId}
          aria-describedby={clientUsage ? footDescId : undefined}
          className={cn(
            ITEM_CLASSES,
            sheetMode && "px-6 text-base",
            "border-transparent text-graphite hover:bg-highlighter hover:text-ink"
          )}
        >
          <span className="flex flex-col">
            <span id={footLabelId} className="text-ink underline underline-offset-4">
              See plans
            </span>
            {clientUsage && (
              <span id={footDescId} className="text-sm text-graphite">
                {clientUsage}
              </span>
            )}
          </span>
        </Link>
      ) : (
        <Link
          href="/clients/new"
          role="menuitem"
          tabIndex={-1}
          onClick={closeMenu}
          aria-labelledby={footLabelId}
          aria-describedby={clientUsage ? footDescId : undefined}
          className={cn(
            ITEM_CLASSES,
            sheetMode && "px-6 text-base",
            "border-transparent text-graphite hover:bg-highlighter hover:text-ink"
          )}
        >
          <Plus className={cn("size-4 shrink-0", clientUsage && "self-start mt-0.5")} aria-hidden="true" />
          <span className="flex flex-col">
            <span id={footLabelId}>New client</span>
            {clientUsage && (
              <span id={footDescId} className="text-sm text-graphite">
                {clientUsage}
              </span>
            )}
          </span>
        </Link>
      )}
    </div>
  );

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => {
          openFocusRef.current = "checked";
          setIsOpen((v) => !v);
        }}
        onKeyDown={handleTriggerKeyDown}
        aria-expanded={isOpen}
        aria-haspopup={sheetMode ? "dialog" : "menu"}
        aria-controls={isOpen && !sheetMode ? menuId : undefined}
        aria-label="Switch client"
        className={cn(
          "flex items-center w-full h-14 gap-2 border-b border-border",
          "hover:bg-highlighter transition-colors duration-150 motion-reduce:transition-none",
          "justify-center lg:justify-start lg:px-4"
        )}
      >
        <span className="size-[18px] bg-border flex items-center justify-center text-xs font-bold shrink-0">
          {initial}
        </span>
        <span className="hidden lg:block flex-1 text-sm font-medium text-ink truncate text-left max-w-[160px]">
          {activeClient ? activeClient.name : isInitialized ? "No client" : ""}
        </span>
        <ChevronDown
          className={cn(
            "hidden lg:block shrink-0 size-4 text-graphite transition-transform duration-150 motion-reduce:transition-none",
            isOpen && "rotate-180"
          )}
          aria-hidden="true"
        />
      </button>

      {isOpen && !sheetMode && menu}

      {sheetMode &&
        // Portaled: the drawer's transform would otherwise contain the fixed sheet.
        createPortal(
          <Dialog
            isOpen={isOpen}
            onClose={() => setIsOpen(false)}
            title="Switch client"
            variant="sheet"
            size="sm"
            triggerRef={triggerRef}
            aboveToasts
          >
            <div data-client-sheet="open">{menu}</div>
          </Dialog>,
          document.body
        )}
    </div>
  );
}
