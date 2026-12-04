"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { Tooltip } from "@/components/ui/Tooltip";
import { useSidebarExpanded } from "./useSidebarExpanded";

interface NavItemProps {
  href: string;
  label: string;
  icon: LucideIcon;
  onClick?: () => void;
  /** Always show the text label (the mobile drawer); no collapsed tooltip. */
  forceLabel?: boolean;
  /** Sub-paths that have their own nav entry, so this item is not also marked current there. */
  excludePrefixes?: string[];
}

/** Whether `pathname` is `href` or below it, and not below one of `excludePrefixes`. */
export function isNavActive(pathname: string, href: string, excludePrefixes: string[] = []): boolean {
  const within = (base: string) => pathname === base || pathname.startsWith(base + "/");
  return within(href) && !excludePrefixes.some(within);
}

export function NavItem({ href, label, icon: Icon, onClick, forceLabel, excludePrefixes }: NavItemProps) {
  const pathname = usePathname() ?? "";
  const active = isNavActive(pathname, href, excludePrefixes);
  const expanded = useSidebarExpanded();

  const link = (
    <Link
      href={href}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      // Collapsed (md to lg) shows the icon only; the name stays the label.
      aria-label={forceLabel ? undefined : label}
      className={cn(
        "group relative flex w-full items-center gap-3 min-h-[44px] px-3 text-sm border-l-2",
        "transition-colors duration-150 motion-reduce:transition-none",
        forceLabel ? "justify-start" : "justify-center lg:justify-start",
        active
          ? "bg-highlighter border-ink text-ink font-medium"
          : "border-transparent text-graphite hover:bg-highlighter hover:text-ink"
      )}
    >
      <Icon
        className={cn(
          "shrink-0 size-[18px]",
          active ? "text-ink" : "text-graphite group-hover:text-ink"
        )}
        aria-hidden="true"
      />
      <span className={cn("truncate font-body", forceLabel ? "block" : "hidden lg:block")}>
        {label}
      </span>
    </Link>
  );

  // The label tooltip exists only while the sidebar is collapsed (md to lg).
  if (forceLabel || expanded) return link;

  return (
    // Fixed, so the scrolling nav list does not clip it.
    <Tooltip content={label} side="right" announce={false} fixed wrapperClassName="flex w-full">
      {link}
    </Tooltip>
  );
}
