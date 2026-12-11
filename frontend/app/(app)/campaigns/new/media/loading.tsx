import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Post my media: the steps, the drop zone and Continue.
export default function PostMyMediaLoading() {
  return (
    <SkeletonGroup label="Post my media">
      <SkeletonHeader back />
      <div className="space-y-8">
        <Skeleton className="h-6 w-80 max-w-full" />
        <Skeleton className="h-56 w-full" />
        <Skeleton className="h-11 w-32" />
      </div>
    </SkeletonGroup>
  );
}
