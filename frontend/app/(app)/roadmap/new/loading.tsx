import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Plan My Week form: labelled fields stacked, then the submit button.
export default function PlanMyWeekFormLoading() {
  return (
    <SkeletonGroup label="Plan My Week">
      <SkeletonHeader back subtitle={false} />
      <div className="space-y-6">
        {Array.from({ length: 4 }, (_, i) => (
          <div key={i} className="space-y-2">
            <Skeleton className="h-3 w-32" />
            <Skeleton className="h-11 w-full" />
          </div>
        ))}
        <Skeleton className="h-11 w-48" />
      </div>
    </SkeletonGroup>
  );
}
