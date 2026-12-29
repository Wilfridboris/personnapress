import Link from "next/link";
import { cn } from "@/lib/utils";

/** The title of a post, which opens its Campaign. Two lines at most; the whole title stays the link's text. */
export function PostTitle({
  title,
  campaignId,
  className,
}: {
  title: string;
  /** Left out by an API from before Story 36-5: plain text then. */
  campaignId?: string;
  className?: string;
}) {
  const text = (
    <span className={cn("line-clamp-2 font-body text-sm font-medium text-ink [overflow-wrap:anywhere]", className)}>
      {title}
    </span>
  );
  if (!campaignId) return <span className="mt-1 block">{text}</span>;
  return (
    <Link
      href={`/campaigns/${campaignId}`}
      className="flex min-h-11 w-fit max-w-full items-center text-ink hover:underline hover:underline-offset-4 md:min-h-6"
    >
      {text}
    </Link>
  );
}
