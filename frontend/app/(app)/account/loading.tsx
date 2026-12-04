import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

export default function AccountLoading() {
  return (
    <SkeletonGroup label="Account">
      <SkeletonHeader subtitle={false} />
      <div className="space-y-6">
        <SkeletonCard lines={3} />
        <SkeletonCard lines={2} />
        <SkeletonCard lines={2} />
      </div>
    </SkeletonGroup>
  );
}
