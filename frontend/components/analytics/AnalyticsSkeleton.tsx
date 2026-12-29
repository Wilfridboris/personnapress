import { Skeleton } from "@/components/ui/Skeleton";

/** The best post is twice as wide as a number. On a phone it and the rate take the whole width. */
export const SUMMARY_GRID = "grid grid-cols-2 gap-4 lg:grid-cols-5";

/** The heading and the four cards of "All platforms". Goes inside a SkeletonGroup. */
export function SummarySkeleton() {
  return (
    <div>
      <Skeleton className="mb-4 h-7 w-44" />
      <div className={SUMMARY_GRID}>
        <Skeleton className="col-span-2 h-40 w-full" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full max-lg:col-span-2" />
      </div>
    </div>
  );
}

/** The heading, the filter and three rows of "Posts". Goes inside a SkeletonGroup. */
export function PostsSkeleton() {
  return (
    <div>
      <Skeleton className="mb-4 h-7 w-24" />
      <Skeleton className="mb-6 h-8 w-full max-w-md max-md:h-11" />
      <div className="space-y-2">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    </div>
  );
}
