"use client";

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
      <ClientSwitcher />
      <SidebarCreateButton />
      {/* Scrolls at every width; the collapsed tooltips are fixed, so it does not clip them. */}
      <MainNav />
      <FooterNav />
    </aside>
  );
}
