"use client";

import Link from "next/link";
import { Info } from "lucide-react";
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { numbersNote } from "@/lib/postMetrics";
import { useClientStore } from "@/lib/stores/useClientStore";

/**
 * Why a post has no numbers, or why the ones it has are old or incomplete. In
 * plain text under the title, not behind a button: it is the only explanation
 * the reader gets. Calm on every row: ConnectionAlerts says once, above the
 * list, what needs doing. Renders nothing when there is nothing to explain.
 */
export function PlatformUnavailableState({ post, now }: { post: PostMetricItem; now: number }) {
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);

  const note = numbersNote(post, now);
  if (!note) return null;

  return (
    <div className="flex items-start gap-1.5 font-body text-xs text-graphite">
      <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-pretty">{note.text}</p>
        {note.link && isInitialized && activeClientId && (
          <Link
            href={`/clients/${activeClientId}/connections`}
            className="mt-1 inline-flex min-h-11 items-center font-medium text-ink underline underline-offset-4 hover:no-underline md:min-h-6"
          >
            {note.link}
          </Link>
        )}
      </div>
    </div>
  );
}
