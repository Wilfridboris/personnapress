import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function AnalyticsLoading() {
  return (
    <SkeletonGroup label="Analytics">
      <SkeletonHeader />
      <div className="mb-8 grid grid-cols-2 gap-4 md:grid-cols-4">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
      <div className="space-y-2">
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </div>
    </SkeletonGroup>
  );
}
