"use client";

import Link from "next/link";
import { Menu, Plus } from "lucide-react";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Button } from "@/components/ui/Button";
import { BrandLogo } from "@/components/brand/BrandMark";
import { BRAND_NAME } from "@/lib/brand";
import { MOBILE_NAV_DRAWER_ID, MOBILE_NAV_TRIGGER_ID } from "./nav-items";

export { MOBILE_NAV_TRIGGER_ID };

export function MobileTopBar() {
  const openMobileDrawer = useUIStore((s) => s.openMobileDrawer);
  const openCreateDialog = useUIStore((s) => s.openCreateDialog);
  const isOpen = useUIStore((s) => s.isMobileDrawerOpen);

  return (
    <header className="flex md:hidden items-center h-14 fixed top-0 left-0 right-0 z-40 bg-paper border-b border-border px-2 gap-2">
      <button
        id={MOBILE_NAV_TRIGGER_ID}
        type="button"
        onClick={openMobileDrawer}
        aria-label="Open navigation"
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-controls={MOBILE_NAV_DRAWER_ID}
        className="flex items-center justify-center min-w-[44px] min-h-[44px] w-11 h-11 shrink-0 rounded-none text-ink hover:bg-highlighter transition-colors motion-reduce:transition-none"
      >
        <Menu className="w-5 h-5" aria-hidden="true" />
      </button>
      {/* Kit section 3: a 44px Create beside the hamburger. */}
      <Button
        variant="primary"
        iconOnly
        iconStart={Plus}
        aria-label="Create"
        aria-haspopup="dialog"
        onClick={openCreateDialog}
        className="shrink-0"
      />
      <Link
        href="/dashboard"
        aria-label={`${BRAND_NAME} home`}
        className="flex items-center min-h-[44px] px-1 min-w-0"
      >
        <BrandLogo markClassName="size-6" wordmarkClassName="text-lg truncate" className="min-w-0" />
      </Link>
    </header>
  );
}
