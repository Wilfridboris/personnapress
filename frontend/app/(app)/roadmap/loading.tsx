import { SkeletonGroup, SkeletonHeader, SkeletonRow } from "@/components/ui/Skeleton";

export default function RoadmapLoading() {
  return (
    <SkeletonGroup label="Plan My Week">
      <SkeletonHeader action />
      <div className="border-t border-border">
        <SkeletonRow thumbnail={false} />
        <SkeletonRow thumbnail={false} />
        <SkeletonRow thumbnail={false} />
      </div>
    </SkeletonGroup>
  );
}
