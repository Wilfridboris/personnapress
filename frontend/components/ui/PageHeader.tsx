"use client";

import { useEffect, useLayoutEffect, useRef } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  returnNavigationFocus,
  subscribeNavigation,
  takeNavigationFocus,
  type NavigationMark,
} from "@/lib/navigation-focus";
import { isModalOpen } from "./Dialog";

export interface PageHeaderBack {
  href: string;
  /** "Back to Content" */
  label: string;
}

export interface PageHeaderProps {
  /** The page's only H1. Wraps; never truncates. */
  title: string;
  /** One line under the title, graphite. */
  subtitle?: string;
  /** Back link on its own line above the title. */
  back?: PageHeaderBack;
  /** A StatusBadge: right of the title on desktop, under it on mobile. */
  status?: React.ReactNode;
  /** At most one primary and two secondary actions. */
  actions?: React.ReactNode;
  /** Quiet extra line, e.g. a save status or a scheduled time. */
  meta?: React.ReactNode;
  /** id for the H1, when a region is labelled by it. */
  titleId?: string;
  className?: string;
}

/**
 * The pathname from the address bar, as AppShell records it with the mark.
 * Read from window, not usePathname, so PageHeader needs no router context.
 */
function currentPathname(): string {
  return window.location.pathname;
}

export function PageHeader({
  title,
  subtitle,
  back,
  status,
  actions,
  meta,
  titleId,
  className,
}: PageHeaderProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  // The navigation mark this H1 took, kept to hand back if it unmounts focused.
  const heldMark = useRef<NavigationMark | null>(null);

  useEffect(() => {
    function focusAfterNavigation() {
      // Open dialogs keep focus. Checked first, so the mark is not spent.
      if (isModalOpen()) return;
      const heading = headingRef.current;
      if (!heading) return;
      const mark = takeNavigationFocus(currentPathname());
      if (!mark) return;
      heldMark.current = mark;
      heading.focus();
    }
    // The mark may be set before this header mounts (a page that loads its
    // data first) or after (AppShell's effect runs after its children's).
    focusAfterNavigation();
    return subscribeNavigation(focusAfterNavigation);
  }, []);

  // A header replaced while its H1 holds the navigation focus (a loading
  // header swapped for another) hands the mark back for the next one on the
  // same pathname. Layout cleanup runs before the H1 leaves the DOM, so the
  // focus check still sees it.
  useLayoutEffect(() => {
    const heading = headingRef.current;
    return () => {
      const mark = heldMark.current;
      if (mark && heading && document.activeElement === heading) {
        heldMark.current = null;
        returnNavigationFocus(mark);
      }
    };
  }, []);

  return (
    <header className={cn("mb-8", className)}>
      {back && (
        <div className="mb-2">
          <Link
            href={back.href}
            className="-ml-1 inline-flex min-h-11 items-center gap-1.5 px-1 text-sm text-graphite transition-colors hover:text-ink md:min-h-8"
          >
            <ArrowLeft className="size-4 shrink-0" aria-hidden="true" />
            {back.label}
          </Link>
        </div>
      )}
      <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
        <div className="min-w-0">
          <div className="flex flex-col items-start gap-2 md:flex-row md:flex-wrap md:items-center md:gap-x-3">
            <h1
              ref={headingRef}
              id={titleId}
              tabIndex={-1}
              className="min-w-0 break-words font-display text-[2.25rem] font-bold leading-[1.15] tracking-[-0.01em] text-ink [overflow-wrap:anywhere]"
            >
              {title}
            </h1>
            {status && <div className="shrink-0">{status}</div>}
          </div>
          {subtitle && <p className="mt-1 text-sm text-graphite">{subtitle}</p>}
          {meta && <div className="mt-2 text-[0.8125rem] text-graphite">{meta}</div>}
        </div>
        {actions && (
          <div className="flex shrink-0 flex-wrap items-center gap-3">{actions}</div>
        )}
      </div>
    </header>
  );
}
