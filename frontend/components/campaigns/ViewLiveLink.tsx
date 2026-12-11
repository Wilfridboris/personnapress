import { cn } from "@/lib/utils";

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
 * Renders nothing for a missing or non-web address.
 */
export function ViewLiveLink({
  href,
  platformName,
  className,
}: {
  href: string | null | undefined;
  /** Names the post for assistive technology: "View live on LinkedIn". */
  platformName?: string;
  className?: string;
}) {
  if (!isWebUrl(href)) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={cn("text-ink underline underline-offset-4 hover:no-underline", className)}
    >
      View live{" "}
      <span className="sr-only">{platformName ? `on ${platformName} (opens in a new tab)` : "(opens in a new tab)"}</span>
    </a>
  );
}
