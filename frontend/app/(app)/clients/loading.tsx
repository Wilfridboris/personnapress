import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function ClientsLoading() {
  return (
    <SkeletonGroup label="all clients">
      <SkeletonHeader subtitle={false} action />
      <div className="space-y-4">
        <SkeletonCard lines={2} />
        <SkeletonCard lines={2} />
        <SkeletonCard lines={2} />
      </div>
    </SkeletonGroup>
  );
}
