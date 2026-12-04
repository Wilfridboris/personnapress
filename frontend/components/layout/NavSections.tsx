"use client";

import { useId } from "react";
import { cn } from "@/lib/utils";
import { useClientStore } from "@/lib/stores/useClientStore";
import { NavItem } from "./NavItem";
import { buildNavSections, type NavItemConfig } from "./nav-items";

/** The active Client's id and name, for `buildNavSections`. */
export function useNavSections() {
  const activeClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients);
  const name = clients.find((c) => c.id === activeClientId)?.name;
  return buildNavSections(activeClientId, name);
}

interface NavListProps {
  items: NavItemConfig[];
  /** Mobile drawer: labels always shown, no collapsed tooltips. */
  forceLabel?: boolean;
  onNavigate?: () => void;
}

function NavList({ items, forceLabel, onNavigate }: NavListProps) {
  return (
    <ul className="flex flex-col">
      {items.map((item) => (
        <li key={item.label}>
          <NavItem {...item} forceLabel={forceLabel} onClick={onNavigate} />
        </li>
      ))}
    </ul>
  );
}

interface MainNavProps {
  forceLabel?: boolean;
  onNavigate?: () => void;
  className?: string;
}

/**
 * Main and Client groups (kit section 3), shared by the sidebar, the collapsed
 * sidebar and the mobile drawer so all three list the same items in the same order.
 */
export function MainNav({ forceLabel, onNavigate, className }: MainNavProps) {
  const { main, client } = useNavSections();
  const groupLabelId = useId();

  return (
    <nav aria-label="Main navigation" className={cn("flex-1 overflow-y-auto pb-2", className)}>
      <NavList items={main} forceLabel={forceLabel} onNavigate={onNavigate} />
      {client && (
        <div
          role="group"
          aria-labelledby={client.label ? groupLabelId : undefined}
          aria-label={client.label ? undefined : "Client"}
          className="mt-2 border-t border-border pt-2"
        >
          {client.label && (
            <p
              id={groupLabelId}
              className={cn(
                "px-3 pb-1 text-xs font-medium text-graphite truncate",
                forceLabel ? "block" : "hidden lg:block"
              )}
            >
              {client.label}
            </p>
          )}
          <NavList items={client.items} forceLabel={forceLabel} onNavigate={onNavigate} />
        </div>
      )}
    </nav>
  );
}

/** Help and Account, at the foot of the sidebar and the drawer. */
export function FooterNav({ forceLabel, onNavigate, className }: MainNavProps) {
  const { footer } = useNavSections();
  return (
    <nav aria-label="Help and account" className={cn("shrink-0 border-t border-border", className)}>
      <NavList items={footer} forceLabel={forceLabel} onNavigate={onNavigate} />
    </nav>
  );
}
