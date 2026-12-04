import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Platform Connections: one card per platform, icon and name left, action right.
export default function ConnectionsLoading() {
  return (
    <SkeletonGroup label="Platform Connections">
      <SkeletonHeader />
      <div className="space-y-4">
        {Array.from({ length: 5 }, (_, i) => (
          <div key={i} className="flex items-center justify-between border border-border bg-white p-5">
            <div className="flex items-center gap-3">
              <Skeleton className="size-5" />
              <div className="space-y-1.5">
                <Skeleton className="h-2.5 w-20" />
                <Skeleton className="h-2 w-16" />
              </div>
            </div>
            <Skeleton className="h-8 w-20" />
          </div>
        ))}
      </div>
    </SkeletonGroup>
  );
}
