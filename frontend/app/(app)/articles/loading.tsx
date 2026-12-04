import { SkeletonGroup, SkeletonHeader, SkeletonRow } from "@/components/ui/Skeleton";

export default function ArticlesLoading() {
  return (
    <SkeletonGroup label="Blog">
      <SkeletonHeader />
      <div className="border border-border bg-white">
        <SkeletonRow thumbnail={false} />
        <SkeletonRow thumbnail={false} />
        <SkeletonRow thumbnail={false} />
        <SkeletonRow thumbnail={false} className="border-b-0" />
      </div>
    </SkeletonGroup>
  );
}
