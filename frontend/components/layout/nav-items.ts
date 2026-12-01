import { BarChart3, CalendarDays, LayoutDashboard, Users, Calendar, Settings } from "lucide-react";
import type { LucideIcon } from "lucide-react";

export interface NavItemConfig {
  href: string;
  label: string;
  icon: LucideIcon;
}

export const NAV_ITEMS: NavItemConfig[] = [
  { href: "/dashboard",   label: "Dashboard",    icon: LayoutDashboard },
  { href: "/clients",     label: "Clients",      icon: Users },
  { href: "/roadmap",     label: "Plan My Week", icon: CalendarDays },
  { href: "/calendar",    label: "Calendar",     icon: Calendar },
  { href: "/analytics",  label: "Analytics",    icon: BarChart3 },
];

export const ACCOUNT_NAV_ITEM: NavItemConfig = {
  href: "/account",
  label: "Account",
  icon: Settings,
};

/** DOM ids shared by MobileTopBar (trigger) and MobileDrawer (dialog). */
export const MOBILE_NAV_TRIGGER_ID = "mobile-nav-trigger";
export const MOBILE_NAV_DRAWER_ID = "mobile-nav-drawer";

/** Matches the client switcher's mobile bottom sheet while it is open. */
export const OPEN_CLIENT_SHEET_SELECTOR = '[data-client-sheet="open"]';

/**
 * Client-scoped entries that live under `/clients/{id}/...` (Connections, and
 * Clips since Story 31.12). The Clients entry is not marked current on them.
 */
export function clientSectionHrefs(clientId: string): { connections: string; clips: string } {
  const base = `/clients/${encodeURIComponent(clientId)}`;
  return { connections: `${base}/connections`, clips: `${base}/clips` };
}
