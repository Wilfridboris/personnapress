"use client";

import { InlineAlert } from "@/components/ui/InlineAlert";
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { connectionProblems } from "@/lib/postMetrics";
import { useClientStore } from "@/lib/stores/useClientStore";

/** One alert for each platform that gives no new numbers until it is connected again. */
export function ConnectionAlerts({ posts, now }: { posts: PostMetricItem[]; now: number }) {
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);

  const problems = connectionProblems(posts, now);
  if (problems.length === 0) return null;

  return (
    <div className="flex flex-col gap-3">
      {problems.map(({ platform, text, after, link }) => (
        <InlineAlert
          key={platform}
          tone="act"
          action={
            isInitialized && activeClientId
              ? { href: `/clients/${activeClientId}/connections`, children: link }
              : undefined
          }
        >
          <p>{text}</p>
          <p className="mt-1 text-xs text-graphite">{after}</p>
        </InlineAlert>
      ))}
    </div>
  );
}
