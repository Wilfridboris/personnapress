import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// The access sheet, the app picker and the tokens.
export default function AiAgentsLoading() {
  return (
    <SkeletonGroup label="AI agents">
      <SkeletonHeader back />
      <div className="space-y-12">
        <SkeletonCard lines={8} />
        <SkeletonCard lines={2} />
        <SkeletonCard lines={2} />
      </div>
    </SkeletonGroup>
  );
}
