import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Review your week: seven day columns of post cards.
export default function ReviewWeekLoading() {
  return (
    <SkeletonGroup label="Review your week">
      <SkeletonHeader back />
      <div className="grid grid-cols-1 gap-4 md:grid-cols-7">
        {Array.from({ length: 7 }, (_, day) => (
          <div key={day} className="space-y-3">
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-32 w-full" />
            {day % 2 === 0 && <Skeleton className="h-32 w-full" />}
          </div>
        ))}
      </div>
    </SkeletonGroup>
  );
}
