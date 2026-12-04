import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Brain Dump: a notes field, a row of choices and the submit button.
export default function BrainDumpLoading() {
  return (
    <SkeletonGroup label="Brain Dump">
      <SkeletonHeader back />
      <div className="space-y-6">
        <Skeleton className="h-64 w-full" />
        <div className="flex flex-wrap gap-3">
          <Skeleton className="h-11 w-32" />
          <Skeleton className="h-11 w-32" />
          <Skeleton className="h-11 w-32" />
        </div>
        <Skeleton className="h-11 w-48" />
      </div>
    </SkeletonGroup>
  );
}
