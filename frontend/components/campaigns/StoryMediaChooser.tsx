"use client";

import { useId, useState } from "react";
import { Film, ImageIcon, Info, XCircle } from "lucide-react";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { LegVideoPicker } from "@/components/campaigns/LegVideoPicker";
import { VideoFormatPreview } from "@/components/campaigns/VideoFormatPreview";
import { MediaFormatPreview } from "@/components/campaigns/MediaFormatPreview";
import { MediaItemsManager } from "@/components/campaigns/MediaItemsManager";
import { cn } from "@/lib/utils";
import type { CampaignPostFormatState } from "@/lib/types";

type StoryMedia = "image" | "video";

interface StoryMediaChooserProps {
  campaignId: string;
  platform: string;
  platformLabel: string;
  formatState: CampaignPostFormatState;
  readOnly: boolean;
}

/**
 * The one control for a Story leg that takes an image OR a video (Story 29.5,
 * the Instagram Story; Story 29.7, the Facebook Story). A two-way
 * choice, Image or Video, shows either the image manager (Story 28.6, one
 * image) or the video picker without a caption (a Story shows no text).
 * Picking an item of the other type replaces the selection, so the leg never
 * holds an image and a video together. The choice opens on the type of the
 * saved item, and again whenever the saved item changes. Video rules from the
 * API show in the Video panel only (while a video is chosen, or while one is
 * being chosen), never next to a chosen image. A chosen video shows the
 * playable preview (Story 29.11): above the picker while editable, alone when
 * read-only.
 */
export function StoryMediaChooser({ campaignId, platform, platformLabel, formatState, readOnly }: StoryMediaChooserProps) {
  const editable = !readOnly && !formatState.locked;
  const groupId = useId();
  const videosQuery = useCampaignVideos(campaignId);
  const selectedId = formatState.media_refs?.[0] ?? null;
  const imagesQuery = useCampaignMediaItems(campaignId);
  const videoIds = new Set((videosQuery.data?.items ?? []).map((item) => item.id));
  const imageIds = new Set((imagesQuery.data?.items ?? []).map((item) => item.id));
  // Epic 29 retro FN-9: a saved ref that is neither a known video nor a known
  // image (a removed video, say) is missing, never shown as an image.
  const selectionMissing =
    !!selectedId &&
    !videoIds.has(selectedId) &&
    videosQuery.isSuccess &&
    imagesQuery.isSuccess &&
    !imageIds.has(selectedId);
  const selectedType: StoryMedia | null =
    selectedId && !selectionMissing ? (videoIds.has(selectedId) ? "video" : "image") : null;

  // The user's own choice of panel; until they pick, it follows the saved item.
  const [picked, setPicked] = useState<StoryMedia | null>(null);
  const [pickedFor, setPickedFor] = useState<string | null>(selectedId);
  if (pickedFor !== selectedId) {
    // The saved item changed (a save, a refetch): follow it again.
    setPickedFor(selectedId);
    setPicked(null);
  }
  const mode: StoryMedia = picked ?? selectedType ?? "image";
  const showVideoRules = mode === "video";
  const rules = formatState.video_limits?.summary ?? [];
  const storyLabel = `${platformLabel} Story`;

  // The image panel never sees a saved video, so choosing an image sends only
  // that image (replacing the video) instead of adding to it.
  const imageState: CampaignPostFormatState =
    selectedType === "video" || selectionMissing
      ? { ...formatState, media_refs: [], content: { caption: "", slides: [] } }
      : formatState;
  const missingLine = selectionMissing ? (
    <p role="status" className="flex items-start gap-1.5 text-sm text-ink" data-story-media-missing="">
      <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
      The media chosen for this {storyLabel} is no longer available.
      {editable ? " Choose an image or a video below." : ""}
    </p>
  ) : null;

  if (selectedId && videosQuery.isLoading) {
    // The saved item's type is not known until the campaign videos load.
    return (
      <p role="status" className="text-sm text-graphite" data-story-media={platform}>
        Loading the {storyLabel} media.
      </p>
    );
  }

  if (selectedId && videosQuery.isError) {
    // Without the video list the saved item's type is unknown: never show a
    // video as an image.
    return (
      <p role="status" className="text-sm text-graphite" data-story-media={platform}>
        The campaign videos could not load, so the {storyLabel} media cannot show. Reload the page to try again.
      </p>
    );
  }

  if (!editable) {
    if (selectionMissing) {
      return <div data-story-media={platform}>{missingLine}</div>;
    }
    if (selectedType === "video") {
      // Story 29.11: the playable 9:16 preview stands alone, with every check.
      return (
        <div data-story-media={platform}>
          <VideoFormatPreview
            campaignId={campaignId}
            platform={platform}
            platformLabel={platformLabel}
            formatState={formatState}
            checks="full"
          />
        </div>
      );
    }
    return (
      <MediaFormatPreview
        campaignId={campaignId}
        platform={platform}
        platformLabel={platformLabel}
        formatState={formatState}
        checks="full"
      />
    );
  }

  const options: { value: StoryMedia; label: string; Icon: typeof ImageIcon }[] = [
    { value: "image", label: "Image", Icon: ImageIcon },
    { value: "video", label: "Video", Icon: Film },
  ];

  return (
    <div className="space-y-6" data-story-media={platform}>
      {missingLine}
      <fieldset className="space-y-2" aria-describedby={`${groupId}-hint`}>
        <legend className="text-xs font-mono uppercase tracking-widest text-graphite">Media for this {storyLabel}</legend>
        <div className="flex flex-wrap gap-2">
          {options.map(({ value, label, Icon }) => {
            const checked = mode === value;
            return (
              <label
                key={value}
                className={cn(
                  "inline-flex min-h-11 min-w-28 cursor-pointer items-center justify-center gap-2 border px-4 text-sm font-medium transition-colors",
                  "focus-within:ring-2 focus-within:ring-ink focus-within:ring-offset-2",
                  checked ? "border-ink bg-ink text-white" : "border-border text-ink hover:border-ink",
                )}
              >
                <input
                  type="radio"
                  name={`${groupId}-story-media`}
                  value={value}
                  checked={checked}
                  onChange={() => setPicked(value)}
                  className="sr-only"
                />
                <Icon className="size-4 shrink-0" aria-hidden="true" />
                {label}
              </label>
            );
          })}
        </div>
        <p id={`${groupId}-hint`} className="flex items-start gap-1.5 text-xs text-graphite">
          <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
          <span>
            A Story publishes one image or one video, with no caption.
            {selectedType && selectedType !== mode
              ? ` Choosing ${mode === "image" ? "an image" : "a video"} replaces the ${selectedType} chosen now.`
              : ""}
          </span>
        </p>
      </fieldset>

      {mode === "video" ? (
        <div className="space-y-4">
          {selectedType === "video" ? (
            // Story 29.11: the playable preview with a short verdict; the picker below lists the checks.
            <VideoFormatPreview
              campaignId={campaignId}
              platform={platform}
              platformLabel={platformLabel}
              formatState={formatState}
              checks="summary"
            />
          ) : null}
          {showVideoRules && rules.length > 0 ? (
            <div className="border border-border p-3">
              <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-1">
                Video rules for this {storyLabel}
              </p>
              <ul className="list-disc ml-5 space-y-0.5 text-sm text-ink">
                {rules.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <LegVideoPicker
            campaignId={campaignId}
            platform={platform}
            platformLabel={platformLabel}
            formatState={selectedType === "image" ? { ...formatState, media_refs: [] } : formatState}
            readOnly={false}
            withCaption={false}
          />
        </div>
      ) : (
        <div className="space-y-6">
          {selectedType !== "video" ? (
            <MediaFormatPreview
              campaignId={campaignId}
              platform={platform}
              platformLabel={platformLabel}
              formatState={formatState}
              checks="summary"
            />
          ) : null}
          <MediaItemsManager
            campaignId={campaignId}
            platform={platform}
            platformLabel={platformLabel}
            formatState={imageState}
          />
        </div>
      )}
    </div>
  );
}
