import { useState } from "react";
import { asUtcDate } from "@/lib/utcDate";
import { cn } from "@/lib/utils";

const STORY_SHOWS_MS = 24 * 60 * 60 * 1000;

/** True for an http(s) address; a post's permalink comes from the platform. */
export function isWebUrl(href: string | null | undefined): href is string {
  if (!href) return false;
  try {
    const { protocol } = new URL(href);
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * "View live": where a published post lives (s23), opening in a new tab.
 * Renders nothing for a missing or non-web address, or for a Story whose 24
 * hours are over.
 */
export function ViewLiveLink({
  href,
  storyPostedAt,
  platformName,
  className,
}: {
  href: string | null | undefined;
  /** When the post went out, given only for a Story. */
  storyPostedAt?: string | null;
  /** Names the post for assistive technology: "View live on LinkedIn". */
  platformName?: string;
  className?: string;
}) {
  const [openedAt] = useState(() => Date.now());
  if (!isWebUrl(href)) return null;
  if (storyPostedAt && openedAt - asUtcDate(storyPostedAt).getTime() > STORY_SHOWS_MS) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={cn(
        "whitespace-nowrap text-ink underline underline-offset-4 hover:no-underline max-md:inline-flex max-md:min-h-11 max-md:items-center",
        className,
      )}
    >
      View live{" "}
      <span className="sr-only">{platformName ? `on ${platformName} (opens in a new tab)` : "(opens in a new tab)"}</span>
    </a>
  );
}
