"use client";

import { useState, useRef, useEffect, useId } from "react";
import { createPortal } from "react-dom";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import { ChevronDown, Check, Plus, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useIsMobile } from "@/hooks/useIsMobile";
import { getFocusableElements, trapTabKey } from "@/lib/focus";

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
   * Render the list as a portaled bottom sheet below md. Only the mobile
   * drawer opts in; the CSS-hidden sidebar instance never mounts a sheet.
   */
  mobileSheet?: boolean;
}

export function ClientSwitcher({ mobileSheet = false }: ClientSwitcherProps = {}) {
  const router = useRouter();
  const pathname = usePathname();
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const sheetRootRef = useRef<HTMLDivElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const sheetMode = mobileSheet && isMobile;
  const sheetTitleId = useId();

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

  const activeClient = clients.find((c) => c.id === activeClientId);
  const initial = activeClient ? activeClient.name[0].toUpperCase() : "C";

  useEffect(() => {
    if (!isOpen) return;

    function handleMouseDown(e: MouseEvent) {
      const target = e.target as Node;
      // The mobile sheet is portaled out of the container; its backdrop
      // handles its own dismissal.
      if (sheetRootRef.current?.contains(target)) return;
      if (containerRef.current && !containerRef.current.contains(target)) {
        setIsOpen(false);
      }
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setIsOpen(false);
        triggerRef.current?.focus();
        return;
      }
      // Keep Tab inside the mobile sheet (the drawer's trap yields to it).
      const sheet = sheetRef.current;
      if (sheetMode && sheet) trapTabKey(e, sheet);
    }

    document.addEventListener("mousedown", handleMouseDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, sheetMode]);

  // Mobile sheet: move focus to the selected (or first) row on open, and again
  // when the client list arrives or changes while focus is not yet inside.
  useEffect(() => {
    if (!isOpen || !sheetMode) return;
    const sheet = sheetRef.current;
    if (!sheet || sheet.contains(document.activeElement)) return;
    const target =
      sheet.querySelector<HTMLElement>('[role="option"][aria-selected="true"]') ??
      sheet.querySelector<HTMLElement>('[role="option"]') ??
      getFocusableElements(sheet)[0];
    target?.focus();
  }, [isOpen, sheetMode, clients.length]);

  /** Closes the sheet and parks focus on the trigger (never in the inert sheet). */
  function dismissSheet() {
    setIsOpen(false);
    triggerRef.current?.focus();
  }

  function selectClient(id: string) {
    setActiveClientId(id);
    if (sheetMode) {
      dismissSheet();
    } else {
      setIsOpen(false);
    }
    router.push(getTargetPath(pathname, id));
  }

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        aria-haspopup={sheetMode ? "dialog" : "listbox"}
        aria-label="Switch client"
        className={cn(
          "flex items-center w-full h-14 gap-2 border-b border-[#E5E5E5]",
          "hover:bg-[#FFF1B8] transition-colors",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111]",
          "justify-center lg:justify-start lg:px-4"
        )}
      >
        <span className="w-[18px] h-[18px] bg-[#E5E5E5] flex items-center justify-center text-xs font-bold shrink-0">
          {initial}
        </span>
        <span className="hidden lg:block flex-1 text-sm font-medium text-[#111111] truncate text-left max-w-[160px]">
          {activeClient ? activeClient.name : isInitialized ? "No client" : ""}
        </span>
        <ChevronDown
          className={cn(
            "hidden lg:block shrink-0 size-4 text-[#555555] transition-transform duration-150",
            isOpen && "rotate-180"
          )}
          aria-hidden="true"
        />
      </button>

      {isOpen && !sheetMode && (
        <div
          role="listbox"
          aria-label="Client list"
          className="absolute top-full left-0 z-50 w-60 bg-[#F9F9F6] border border-[#111111] shadow-[4px_4px_0px_#111111] py-1"
        >
          {clients.length === 0 ? (
            <div className="px-3 py-2 text-sm text-[#555555]">
              No clients yet.{" "}
              <Link
                href="/clients/new"
                className="text-[#111111] underline hover:no-underline"
                onClick={() => setIsOpen(false)}
              >
                Create client
              </Link>
            </div>
          ) : (
            <>
              {clients.map((client) => {
                const isActive = client.id === activeClientId;
                return (
                  <button
                    key={client.id}
                    role="option"
                    aria-selected={isActive}
                    type="button"
                    onClick={() => selectClient(client.id)}
                    className={cn(
                      "flex items-center gap-2 w-full py-2 px-3 text-[0.9375rem] text-left transition-colors",
                      isActive
                        ? "bg-[#FFF1B8] text-[#111111] border-l-2 border-[#111111]"
                        : "text-[#555555] hover:bg-[#FFF1B8]"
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
              {!planAtLimit && (
                <div className="border-t border-border mt-1">
                  <Link
                    href="/clients/new"
                    onClick={() => setIsOpen(false)}
                    className="flex items-center gap-2 w-full py-2 px-3 text-[0.9375rem] text-graphite hover:bg-highlighter hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ink"
                  >
                    <Plus className="size-4 shrink-0" aria-hidden="true" />
                    <span>New client</span>
                  </Link>
                </div>
              )}
              {planAtLimit && (
                <div className="border-t border-border mt-1 px-3 py-2">
                  <p className="text-xs text-graphite">
                    {clients.length}/{clientLimit} clients &middot;{" "}
                    <Link
                      href={CHOOSE_PLAN_HREF}
                      onClick={() => setIsOpen(false)}
                      className="text-ink underline hover:no-underline focus-visible:outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ink"
                    >
                      Upgrade plan
                    </Link>
                  </p>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {sheetMode &&
        createPortal(
          <div ref={sheetRootRef}>
            <div
              aria-hidden="true"
              data-testid="client-sheet-backdrop"
              onClick={dismissSheet}
              className={cn(
                "fixed inset-0 z-[60] bg-[#111111]/40 transition-opacity duration-300 motion-reduce:transition-none",
                isOpen ? "opacity-100" : "opacity-0 pointer-events-none"
              )}
            />
            <div
              ref={sheetRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby={sheetTitleId}
              aria-hidden={isOpen ? undefined : true}
              inert={!isOpen}
              data-client-sheet={isOpen ? "open" : "closed"}
              className={cn(
                "fixed bottom-0 inset-x-0 z-[70] max-h-[60dvh] overflow-y-auto overscroll-contain",
                "border-t border-[#111111] bg-[#FFFFFF] rounded-none pb-[env(safe-area-inset-bottom)]",
                "transition-transform duration-300 ease-out motion-reduce:transition-none",
                isOpen ? "translate-y-0" : "translate-y-full"
              )}
            >
              <div className="sticky top-0 z-10 flex items-center justify-between gap-2 bg-[#FFFFFF] border-b border-[#E5E5E5] pl-4 pr-1">
                <h2
                  id={sheetTitleId}
                  className="font-heading text-lg font-bold text-[#111111] py-2"
                >
                  Switch client
                </h2>
                <button
                  type="button"
                  onClick={dismissSheet}
                  aria-label="Close client list"
                  className="flex items-center justify-center min-h-[44px] min-w-[44px] rounded-none text-[#111111] hover:bg-[#FFF1B8] transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#111111]"
                >
                  <X className="size-5" aria-hidden="true" />
                </button>
              </div>
              {clients.length === 0 ? (
                <div className="px-4 pb-4 text-sm text-[#555555]">
                  <p className="mb-2">No clients yet.</p>
                  <Link
                    href="/clients/new"
                    onClick={dismissSheet}
                    className="flex items-center w-full min-h-[44px] text-[#111111] underline hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#111111]"
                  >
                    Create client
                  </Link>
                </div>
              ) : (
                <>
                  <div role="listbox" aria-label="Client list" className="pb-1">
                    {clients.map((client) => {
                      const isActive = client.id === activeClientId;
                      return (
                        <button
                          key={client.id}
                          role="option"
                          aria-selected={isActive}
                          type="button"
                          onClick={() => selectClient(client.id)}
                          className={cn(
                            "flex items-center gap-2 w-full min-h-[44px] py-2 px-4 text-base text-left rounded-none transition-colors motion-reduce:transition-none",
                            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#111111]",
                            isActive
                              ? "bg-[#FFF1B8] text-[#111111] border-l-2 border-[#111111]"
                              : "text-[#555555] hover:bg-[#FFF1B8]"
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
                  </div>
                  {!planAtLimit && (
                    <div className="border-t border-[#E5E5E5] pb-2">
                      <Link
                        href="/clients/new"
                        onClick={dismissSheet}
                        className="flex items-center gap-2 w-full min-h-[44px] py-2 px-4 text-base text-[#555555] hover:bg-[#FFF1B8] hover:text-[#111111] transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#111111]"
                      >
                        <Plus className="size-4 shrink-0" aria-hidden="true" />
                        <span>New client</span>
                      </Link>
                    </div>
                  )}
                  {planAtLimit && (
                    <div className="border-t border-[#E5E5E5] px-4 pt-2 pb-4">
                      <p className="text-xs text-[#555555] mb-1">
                        {clients.length}/{clientLimit} clients
                      </p>
                      <Link
                        href={CHOOSE_PLAN_HREF}
                        onClick={dismissSheet}
                        className="flex items-center w-full min-h-[44px] text-base text-[#111111] underline hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#111111]"
                      >
                        Upgrade plan
                      </Link>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
