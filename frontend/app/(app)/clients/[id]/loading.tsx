import { Skeleton, SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function ClientLoading() {
  return (
    <SkeletonGroup label="Client">
      <SkeletonHeader />
      <div className="mb-6 flex gap-6 border-b border-border pb-3" aria-hidden="true">
        <Skeleton className="h-4 w-16" />
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-4 w-24" />
      </div>
      <div className="space-y-6">
        <SkeletonCard lines={3} />
        <SkeletonCard lines={2} />
      </div>
    </SkeletonGroup>
  );
}
