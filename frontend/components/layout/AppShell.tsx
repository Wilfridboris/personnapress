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

// The Campaign page (not /campaigns/new) is 1080px wide at lg (Kit 6.1).
const WIDE_CONTENT_PATH = /^\/campaigns\/(?!new$)[^/]+$/;

/** Content width: 1080px plus the lg side padding on the Campaign page, max-w-5xl elsewhere. */
export function contentWidthClass(pathname: string | null): string {
  return pathname && WIDE_CONTENT_PATH.test(pathname)
    ? "max-w-5xl lg:max-w-[calc(1080px+6rem)]"
    : "max-w-5xl";
}

interface AppShellProps {
  children: React.ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const pathname = usePathname();
  const closeMobileDrawer = useUIStore((s) => s.closeMobileDrawer);
  const isMobileDrawerOpen = useUIStore((s) => s.isMobileDrawerOpen);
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
      <Sidebar />
      <MobileTopBar />
      <TrialNudgeToast />
      <UpgradePromptModal />
      <CreateDialog />
      <main
        inert={isMobileDrawerOpen}
        className="md:ml-14 lg:ml-60 pt-14 md:pt-0 min-h-screen"
      >
        {/* Inside <main> so the fixed sidebar and mobile top bar never cover it. */}
        <TrialBanner />
        <div className={`${contentWidthClass(pathname)} px-4 md:px-8 lg:px-12 py-8 mx-auto`}>
          {children}
        </div>
      </main>
      <MobileDrawer />
    </div>
  );
}
