import { SkeletonCard, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";

// Brand Voice: the profile in a few text sections.
export default function BrandVoiceLoading() {
  return (
    <SkeletonGroup label="Brand Voice">
      <SkeletonHeader back />
      <div className="space-y-6">
        <SkeletonCard lines={4} />
        <SkeletonCard lines={3} />
        <SkeletonCard lines={3} />
      </div>
    </SkeletonGroup>
  );
}
