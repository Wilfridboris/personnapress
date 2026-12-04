import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Brand voice: the profile in a few text sections.
export default function BrandVoiceLoading() {
  return (
    <SkeletonGroup label="Brand voice">
      <SkeletonHeader back />
      <div className="space-y-6">
        <SkeletonCard lines={4} />
        <SkeletonCard lines={3} />
        <SkeletonCard lines={3} />
      </div>
    </SkeletonGroup>
  );
}
