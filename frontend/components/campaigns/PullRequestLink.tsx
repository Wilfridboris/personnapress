import { clsx } from "clsx";

interface PullRequestLinkProps {
  href: string;
  className?: string;
}

function isWebUrl(href: string): boolean {
  try {
    const { protocol } = new URL(href);
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * An open GitHub pull request is a link next to the status badge, not a status.
 * The URL comes from the backend, so only http(s) links render.
 */
export function PullRequestLink({ href, className }: PullRequestLinkProps) {
  if (!isWebUrl(href)) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={clsx(
        "font-body text-label text-ink underline underline-offset-2 hover:text-graphite transition-colors",
        className,
      )}
    >
      Pull request open
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  );
}
