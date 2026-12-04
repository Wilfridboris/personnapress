import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function CalendarLoading() {
  return (
    <SkeletonGroup label="Calendar">
      <SkeletonHeader />
      <div className="mb-4 flex items-center justify-between" aria-hidden="true">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-11 w-28" />
      </div>
      <div className="grid grid-cols-7 gap-px border border-border bg-border" aria-hidden="true">
        {Array.from({ length: 42 }, (_, i) => (
          <div key={i} className="min-h-20 bg-white p-2 max-md:min-h-12">
            <Skeleton className="h-3 w-5" />
          </div>
        ))}
      </div>
    </SkeletonGroup>
  );
}
