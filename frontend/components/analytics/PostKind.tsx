import { PlatformIcon } from "@/components/ui/PlatformIcon";
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { postKind } from "@/lib/postMetrics";

/** "Instagram Reel" beside the platform's icon, with a "Trial" tag for a Trial Reel. */
export function PostKind({
  post,
}: {
  post: Pick<PostMetricItem, "platform" | "post_format" | "trial">;
}) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-1 font-body text-xs font-medium text-graphite">
      <span className="inline-flex items-center gap-1.5">
        <PlatformIcon platform={post.platform} className="size-3.5 shrink-0" color="brand" />
        {postKind(post.platform, post.post_format)}
      </span>
      {post.trial && (
        <span className="border border-ink px-1.5 text-xs font-normal leading-5 text-ink">Trial</span>
      )}
    </span>
  );
}
