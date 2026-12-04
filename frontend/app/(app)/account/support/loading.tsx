import { SkeletonGroup, SkeletonHeader, SkeletonText } from "@/components/ui/Skeleton";

// Help & Support: a few paragraphs of text.
export default function SupportLoading() {
  return (
    <SkeletonGroup label="Help & Support">
      <SkeletonHeader subtitle={false} />
      <div className="max-w-2xl space-y-6">
        <SkeletonText lines={3} />
        <SkeletonText lines={4} />
        <SkeletonText lines={2} />
      </div>
    </SkeletonGroup>
  );
}
