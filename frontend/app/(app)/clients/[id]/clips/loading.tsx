import { Skeleton, SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function ClipsLoading() {
  return (
    <SkeletonGroup label="Clips">
      <SkeletonHeader />
      <Skeleton className="mb-8 h-28 w-full" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <SkeletonCard media lines={1} />
        <SkeletonCard media lines={1} />
        <SkeletonCard media lines={1} />
      </div>
    </SkeletonGroup>
  );
}
