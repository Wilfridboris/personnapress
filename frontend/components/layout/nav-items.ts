import {
  BarChart3,
  BookOpen,
  Building2,
  CalendarDays,
  CalendarRange,
  CircleHelp,
  Files,
  LayoutDashboard,
  Scissors,
  UserRound,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export interface NavItemConfig {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Sub-paths that have their own nav entry, so this item is not also marked current there. */
  excludePrefixes?: string[];
}

export interface NavSections {
  /** Dashboard to Analytics, in kit section 3 order. */
  main: NavItemConfig[];
  /** The active Client's group; null without an active Client. */
  client: { label: string; items: NavItemConfig[] } | null;
  /** Help and Account, at the foot. */
  footer: NavItemConfig[];
}

export const ACCOUNT_NAV_ITEM: NavItemConfig = {
  href: "/account",
  label: "Account",
  icon: UserRound,
};

export const HELP_NAV_ITEM: NavItemConfig = {
  href: "/account/support",
  label: "Help",
  icon: CircleHelp,
};

/** DOM ids shared by MobileTopBar (trigger) and MobileDrawer (dialog). */
export const MOBILE_NAV_TRIGGER_ID = "mobile-nav-trigger";
export const MOBILE_NAV_DRAWER_ID = "mobile-nav-drawer";

/** Matches the client switcher's mobile sheet while it is open. */
export const OPEN_CLIENT_SHEET_SELECTOR = '[data-client-sheet="open"]';

/**
 * The active Client's Clips library, the one client-scoped entry in the main
 * group (Story 31.12). The Client entry is not marked current there.
 */
export function clientClipsHref(clientId: string): string {
  return `/clients/${encodeURIComponent(clientId)}/clips`;
}

/**
 * The one source for the sidebar, the collapsed sidebar and the mobile drawer
 * (kit section 3). Without an active Client, Clips and the Client group are
 * hidden. Create is not a link and is rendered by each surface above `main`.
 */
export function buildNavSections(
  activeClientId: string | null,
  activeClientName?: string
): NavSections {
  const clipsHref = activeClientId ? clientClipsHref(activeClientId) : null;

  const main: NavItemConfig[] = [
    { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
    { href: "/campaigns", label: "Content", icon: Files },
    { href: "/calendar", label: "Calendar", icon: CalendarDays },
    ...(clipsHref ? [{ href: clipsHref, label: "Clips", icon: Scissors }] : []),
    { href: "/articles", label: "Blog", icon: BookOpen },
    { href: "/roadmap", label: "Plan My Week", icon: CalendarRange },
    { href: "/analytics", label: "Analytics", icon: BarChart3 },
  ];

  const client =
    activeClientId && clipsHref
      ? {
          label: activeClientName ?? "",
          items: [
            {
              href: `/clients/${encodeURIComponent(activeClientId)}`,
              label: "Client",
              icon: Building2,
              excludePrefixes: [clipsHref],
            },
          ],
        }
      : null;

  return { main, client, footer: [HELP_NAV_ITEM, ACCOUNT_NAV_ITEM] };
}
