import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// New client: name and website fields, then the submit button.
export default function NewClientLoading() {
  return (
    <SkeletonGroup label="New client">
      <SkeletonHeader subtitle={false} />
      <div className="max-w-xl space-y-6">
        {Array.from({ length: 2 }, (_, i) => (
          <div key={i} className="space-y-2">
            <Skeleton className="h-3 w-24" />
            <Skeleton className="h-11 w-full" />
          </div>
        ))}
        <Skeleton className="h-11 w-40" />
      </div>
    </SkeletonGroup>
  );
}
