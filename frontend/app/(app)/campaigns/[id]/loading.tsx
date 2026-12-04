import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function CampaignLoading() {
  return (
    <SkeletonGroup label="Campaign">
      <SkeletonHeader back action />
      <div className="space-y-6">
        <SkeletonCard media lines={4} />
        <SkeletonCard lines={3} />
        <SkeletonCard lines={3} />
      </div>
    </SkeletonGroup>
  );
}
