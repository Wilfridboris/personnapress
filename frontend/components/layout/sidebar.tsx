"use client";

import Link from "next/link";
import { BrandLogo } from "@/components/brand/BrandMark";
import { BRAND_NAME } from "@/lib/brand";
import { ClientSwitcher } from "./ClientSwitcher";
import { SidebarCreateButton } from "./CreateButton";
import { FooterNav, MainNav } from "./NavSections";

/**
 * Desktop sidebar (kit section 3), 240px from lg and collapsed to 56px icons
 * from md to lg. Items come from `nav-items.ts`.
 */
export function Sidebar() {
  return (
    <aside
      aria-label="Sidebar"
      className="hidden md:flex flex-col h-screen fixed left-0 top-0 z-40 w-14 lg:w-60 bg-paper border-r border-border"
    >
      {/* The mark alone while collapsed (md), the full lockup from lg. */}
      <Link
        href="/dashboard"
        aria-label={`${BRAND_NAME} home`}
        className={
          "shrink-0 flex items-center h-14 border-b border-border justify-center lg:justify-start lg:px-4 " +
          "hover:bg-highlighter transition-colors duration-150 motion-reduce:transition-none " +
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ink"
        }
      >
        <BrandLogo markClassName="size-6" wordmarkClassName="hidden lg:inline text-lg" />
      </Link>
      <ClientSwitcher />
      <SidebarCreateButton />
      {/* Scrolls at every width; the collapsed tooltips are fixed, so it does not clip them. */}
      <MainNav />
      <FooterNav />
    </aside>
  );
}
