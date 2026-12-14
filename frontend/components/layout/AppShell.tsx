"use client";

import { useEffect, useRef } from "react";
import { usePathname } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import { clientsApi, subscriptionsApi } from "@/lib/api";
import { markClientNavigation } from "@/lib/navigation-focus";
import { isPlanBlockedStatus } from "@/lib/plans/blocked";
import { Sidebar } from "./sidebar";
import { MobileTopBar } from "./MobileTopBar";
import { MobileDrawer } from "./MobileDrawer";
import { TrialNudgeToast } from "./TrialNudgeToast";
import { TrialBanner } from "./TrialBanner";
import { UpgradePromptModal } from "@/components/common/UpgradePromptModal";
import { CreateDialog } from "@/components/create/CreateDialog";

/** The skip link's target. */
export const MAIN_CONTENT_ID = "main-content";

// The Campaign page (not /campaigns/new) is 1080px wide at lg (Kit 6.1).
const WIDE_CONTENT_PATH = /^\/campaigns\/(?!new$)[^/]+$/;

/** Content width: 1080px plus the lg side padding on the Campaign page, max-w-5xl elsewhere. */
export function contentWidthClass(pathname: string | null): string {
  return pathname && WIDE_CONTENT_PATH.test(pathname)
    ? "max-w-5xl lg:max-w-[calc(1080px+6rem)]"
    : "max-w-5xl";
}

/**
 * WCAG 2.4.1: the first Tab stop skips the sidebar and top bar. It moves
 * focus to <main> without changing the address (no hash, no history entry).
 * While the mobile drawer is open <main> is inert, so the link is not offered.
 */
export function SkipLink() {
  const isMobileDrawerOpen = useUIStore((s) => s.isMobileDrawerOpen);
  if (isMobileDrawerOpen) return null;
  return (
    <a
      href={`#${MAIN_CONTENT_ID}`}
      onClick={(e) => {
        e.preventDefault();
        document.getElementById(MAIN_CONTENT_ID)?.focus();
      }}
      className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-[90] focus:inline-flex focus:min-h-11 focus:items-center focus:border focus:border-ink focus:bg-paper focus:px-4 focus:text-sm focus:font-medium focus:text-ink"
    >
      Skip to content
    </a>
  );
}

/**
 * The app's <main>: the skip link's target, inert while the mobile drawer is
 * open, clear of the fixed sidebar and top bar, with the content width for
 * the current page. Pages render inside it.
 */
export function AppMain({ children, banner }: { children: React.ReactNode; banner?: React.ReactNode }) {
  const pathname = usePathname();
  const isMobileDrawerOpen = useUIStore((s) => s.isMobileDrawerOpen);
  return (
    <main
      id={MAIN_CONTENT_ID}
      tabIndex={-1}
      inert={!!isMobileDrawerOpen}
      className="md:ml-14 lg:ml-60 pt-14 md:pt-0 min-h-screen"
    >
      {banner}
      <div className={`${contentWidthClass(pathname)} px-4 md:px-8 lg:px-12 py-8 mx-auto`}>{children}</div>
    </main>
  );
}

interface AppShellProps {
  children: React.ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const pathname = usePathname();
  const closeMobileDrawer = useUIStore((s) => s.closeMobileDrawer);
  const queryClient = useQueryClient();

  useEffect(() => {
    closeMobileDrawer();
  }, [pathname, closeMobileDrawer]);

  // A pathname change after the first render is a client-side navigation:
  // PageHeader moves focus to the new page's H1 (Kit 4.5). Comparing with the
  // last pathname keeps the first load (and Strict Mode's re-run) out of it.
  const lastPathname = useRef(pathname);
  useEffect(() => {
    if (lastPathname.current === pathname) return;
    lastPathname.current = pathname;
    // The address bar's pathname, which PageHeader compares against.
    markClientNavigation(window.location.pathname);
  }, [pathname]);

  useEffect(() => {
    subscriptionsApi
      .getStatus()
      .then(({ status }) => {
        // The light status check can see a blocked plan before the cached
        // subscription does: refetch it so the banner and reasons show.
        if (isPlanBlockedStatus(status)) {
          queryClient.invalidateQueries({ queryKey: ["subscription"] });
        }
      })
      .catch(() => {/* silent: the banner updates on the next subscription refetch */});
  }, [queryClient]);

  useEffect(() => {
    async function initClients() {
      try {
        const data = await clientsApi.list();
        const { clients } = data;
        const store = useClientStore.getState();
        store.setClients(clients);
        store.setPlanInfo(data.plan_at_limit, data.plan_tier, data.client_limit);

        // A saved id the loaded list does not hold (a deleted Client, another
        // account) is replaced by the first Client, or cleared when there are
        // none. Only here, after a successful load: never while loading or on error.
        const currentId = store.activeClientId;
        if (!currentId || !clients.some((c) => c.id === currentId)) {
          if (clients.length > 0) {
            store.setActiveClientId(clients[0].id);
          } else if (currentId) {
            useClientStore.setState({ activeClientId: null });
          }
        }
      } catch {
        // The store stays empty; pages say the list could not be loaded.
        useClientStore.getState().setLoadFailed(true);
      } finally {
        useClientStore.getState().setInitialized();
      }
    }

    initClients();
  }, []);

  return (
    <div className="min-h-screen bg-[#F9F9F6]">
      <SkipLink />
      <Sidebar />
      <MobileTopBar />
      <TrialNudgeToast />
      <UpgradePromptModal />
      <CreateDialog />
      {/* The trial banner sits inside <main> so the fixed sidebar and top bar never cover it. */}
      <AppMain banner={<TrialBanner />}>{children}</AppMain>
      <MobileDrawer />
    </div>
  );
}
