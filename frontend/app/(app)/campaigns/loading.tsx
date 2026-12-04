import { SkeletonGroup, SkeletonHeader, SkeletonRow } from "@/components/ui/Skeleton";

export default function CampaignsLoading() {
  return (
    <SkeletonGroup label="Campaigns">
      <SkeletonHeader action />
      <div className="border-t border-border">
        <SkeletonRow />
        <SkeletonRow />
        <SkeletonRow />
        <SkeletonRow />
        <SkeletonRow />
      </div>
    </SkeletonGroup>
  );
}
