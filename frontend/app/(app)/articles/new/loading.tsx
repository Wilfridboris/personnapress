import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function NewArticleLoading() {
  return (
    <SkeletonGroup label="New article" className="mx-auto max-w-3xl">
      <SkeletonHeader back />
      <div className="space-y-4">
        <Skeleton className="h-64 w-full" />
        <Skeleton className="h-28 w-full" />
      </div>
    </SkeletonGroup>
  );
}
