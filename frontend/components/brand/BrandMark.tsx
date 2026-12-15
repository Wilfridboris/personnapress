import { BRAND_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

/** One L piece of the open-quote mark; the second is the same piece turned 180 degrees. */
export const BRAND_MARK_PATH =
  "M0 22A22 22 0 0 1 22 0H56V22A8 8 0 0 1 48 30H36A12 12 0 0 0 24 42V62H0Z";

interface BrandMarkProps {
  className?: string;
  /**
   * Accessible name. Give it when the mark stands alone; leave it out when the
   * mark sits inside a labelled link or next to the wordmark (it is then decorative).
   */
  title?: string;
}

/** The PersonPress mark. Fills with `currentColor`, so it works ink-on-paper and paper-on-ink. */
export function BrandMark({ className, title }: BrandMarkProps) {
  const name = title?.trim();
  // A blank title names nothing, so the mark stays decorative.
  const labelled = Boolean(name);
  return (
    <svg
      viewBox="0 0 100 100"
      fill="currentColor"
      xmlns="http://www.w3.org/2000/svg"
      className={cn("shrink-0", className)}
      {...(labelled ? { role: "img", "aria-label": name } : { "aria-hidden": true, focusable: false })}
    >
      {labelled && <title>{name}</title>}
      <path d={BRAND_MARK_PATH} />
      <path d={BRAND_MARK_PATH} transform="rotate(180 50 50)" />
    </svg>
  );
}

interface BrandLogoProps {
  className?: string;
  /** Classes for the mark (sets its size). */
  markClassName?: string;
  /** Classes for the wordmark (sets its size, or hides it at some breakpoints). */
  wordmarkClassName?: string;
}

/**
 * Lockup: mark plus the "PersonPress" wordmark. Decorative inside a labelled
 * link; the visible wordmark gives it a name when it stands alone.
 */
export function BrandLogo({ className, markClassName, wordmarkClassName }: BrandLogoProps) {
  return (
    <span className={cn("inline-flex items-center gap-2 text-ink", className)}>
      <BrandMark className={cn("size-6", markClassName)} />
      <span className={cn("font-body text-lg font-semibold leading-none tracking-tight", wordmarkClassName)}>
        {BRAND_NAME}
      </span>
    </span>
  );
}
