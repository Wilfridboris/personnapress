"use client";

import { Clapperboard, HelpCircle, Newspaper, Plug } from "lucide-react";
import { useClientStore } from "@/lib/stores/useClientStore";
import { ClientSwitcher } from "./ClientSwitcher";
import { NavItem } from "./NavItem";
import { NAV_ITEMS, ACCOUNT_NAV_ITEM, clientSectionHrefs } from "./nav-items";

export function Sidebar() {
  const { activeClientId } = useClientStore();
  const calendarIdx = NAV_ITEMS.findIndex((item) => item.label === "Calendar");
  const clientsHref = activeClientId ? `/clients/${activeClientId}` : "/clients";
  const section = activeClientId ? clientSectionHrefs(activeClientId) : null;
  const clientsExclude = section ? [section.connections, section.clips] : undefined;

  return (
    <aside
      aria-label="Sidebar"
      className="hidden md:flex flex-col h-screen fixed left-0 top-0 z-40 w-14 lg:w-60 bg-[#F9F9F6] border-r border-[#E5E5E5]"
    >
      <ClientSwitcher />
      <nav
        aria-label="Main navigation"
        className="flex-1 overflow-y-auto py-2"
      >
        {NAV_ITEMS.slice(0, calendarIdx).map((item) => (
          <NavItem key={item.href} {...item} href={item.href === "/clients" ? clientsHref : item.href} excludePrefixes={item.href === "/clients" ? clientsExclude : undefined} />
        ))}
        {activeClientId && (
          <NavItem
            href="/articles"
            label="My Blog"
            icon={Newspaper}
          />
        )}
        {activeClientId && (
          <NavItem
            href={`/clients/${activeClientId}/connections`}
            label="Connections"
            icon={Plug}
          />
        )}
        {section && (
          <NavItem
            href={section.clips}
            label="Clips"
            icon={Clapperboard}
          />
        )}
        {NAV_ITEMS.slice(calendarIdx).map((item) => (
          <NavItem key={item.href} {...item} href={item.href === "/clients" ? clientsHref : item.href} excludePrefixes={item.href === "/clients" ? clientsExclude : undefined} />
        ))}
      </nav>
      <div className="border-t border-[#E5E5E5] shrink-0">
        <NavItem href="/account/support" label="Help" icon={HelpCircle} />
        <NavItem {...ACCOUNT_NAV_ITEM} />
      </div>
    </aside>
  );
}
