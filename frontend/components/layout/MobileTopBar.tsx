"use client";

import Link from "next/link";
import { Menu } from "lucide-react";
import { useUIStore } from "@/lib/stores/useUIStore";
import { MOBILE_NAV_DRAWER_ID, MOBILE_NAV_TRIGGER_ID } from "./nav-items";

export { MOBILE_NAV_TRIGGER_ID };

export function MobileTopBar() {
  const openMobileDrawer = useUIStore((s) => s.openMobileDrawer);
  const isOpen = useUIStore((s) => s.isMobileDrawerOpen);

  return (
    <header className="flex md:hidden items-center h-14 fixed top-0 left-0 right-0 z-40 bg-[#F9F9F6] border-b border-[#E5E5E5] px-2 gap-2">
      <button
        id={MOBILE_NAV_TRIGGER_ID}
        type="button"
        onClick={openMobileDrawer}
        aria-label="Open navigation"
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-controls={MOBILE_NAV_DRAWER_ID}
        className="flex items-center justify-center min-w-[44px] min-h-[44px] w-11 h-11 shrink-0 rounded-none text-[#111111] hover:bg-[#FFF1B8] transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111]"
      >
        <Menu className="w-5 h-5" aria-hidden="true" />
      </button>
      <Link
        href="/dashboard"
        className="flex items-center min-h-[44px] px-1 font-display font-bold text-[#111111] text-lg truncate focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111]"
      >
        PersonnaPress
      </Link>
    </header>
  );
}
