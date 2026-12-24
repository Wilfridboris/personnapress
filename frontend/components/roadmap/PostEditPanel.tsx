"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import Image from "next/image";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FieldError } from "@/components/ui/FieldError";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { campaignsApi, roadmapsApi, APIError } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useStickyFooter } from "@/hooks/useStickyFooter";
import { cn } from "@/lib/utils";
import type { RoadmapCampaignSummary, RoadmapStatus } from "@/lib/types";
import { postImageAlt } from "./PostCard";
import { KEEP_OPEN, PostVideoSection } from "./PostVideoSection";
import {
  activeFormat,
  canChangeMedia,
  lanePlatform,
  mediaLockedReason,
  takesVideo,
  videoFormatsOf,
  type RoadmapPost,
} from "./postFormat";

const MAX_FILE_BYTES = 5 * 1024 * 1024;

// The actions bar is a sticky bottom bar only below md (Tailwind's max-md).
const NARROW_QUERY = "(max-width: 767.98px)";

function subscribeNarrow(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const mql = window.matchMedia(NARROW_QUERY);
  mql.addEventListener("change", onChange);
  return () => mql.removeEventListener("change", onChange);
}

function isNarrowViewport() {
  return typeof window.matchMedia === "function" && window.matchMedia(NARROW_QUERY).matches;
}

interface PostEditPanelProps {
  campaign: RoadmapCampaignSummary;
  charLimit: number;
  postText: string | null;
  platformLabel: string;
  readOnly?: boolean;
  /**
   * The week plan's status. With it, the format and video follow the backend
   * rule exactly: any post while the plan is `ready`; after approve, only a
   * post left unscheduled. Without it, only a post with no time may change.
   */
  planStatus?: RoadmapStatus | string | null;
  /** Overrides the rule above when given. */
  mediaEditable?: boolean;
  onClose: () => void;
  onUpdate: (updates: Partial<RoadmapCampaignSummary>) => void;
}

export function PostEditPanel({
  campaign,
  charLimit,
  postText,
  platformLabel,
  readOnly = false,
  planStatus,
  mediaEditable,
  onClose,
  onUpdate,
}: PostEditPanelProps) {
  const post: RoadmapPost = campaign;
  const { activeClientId } = useClientStore();
  // Below md the actions bar sticks to the bottom: keep toasts above it.
  const stickyFooterRef = useStickyFooter();
  const isNarrow = useSyncExternalStore(subscribeNarrow, isNarrowViewport, () => false);

  // State is initialized from props on mount (parent uses AnimatePresence to remount on each open)
  const [text, setText] = useState(postText ?? "");
  const [imagePreview, setImagePreview] = useState<string | null>(campaign.image_url);
  // A new upload drops the stored alt: it described the old image.
  const [imageAlt, setImageAlt] = useState(() => postImageAlt(campaign));
  const [format, setFormat] = useState(() => activeFormat(post));
  const [videoBusy, setVideoBusy] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  // Errors that belong to one control sit under it; anything else is a save failure.
  const [titleError, setTitleError] = useState<string | null>(null);
  const [bodyError, setBodyError] = useState<string | null>(null);
  const [imageError, setImageError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  // The control to focus once it is enabled again (it may be disabled while saving).
  const focusTargetRef = useRef<"title" | "body" | "image" | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const imageButtonRef = useRef<HTMLButtonElement>(null);
  const isBlog = campaign.platform_hint === "blog_full";
  const offersFormats = !isBlog && lanePlatform(post) !== "blog" && videoFormatsOf(post).length > 1;
  const canEditMedia = mediaEditable ?? (!readOnly && canChangeMedia(post, planStatus));
  const showImage = !readOnly && !takesVideo(format);
  const titleInputId = `post-edit-title-${campaign.id}`;
  const bodyInputId = `post-edit-body-${campaign.id}`;
  const imageErrorId = `post-edit-image-error-${campaign.id}`;

  // After the render that shows an error, move focus to the invalid control
  // so its error is read through aria-describedby.
  useEffect(() => {
    const target = focusTargetRef.current;
    if (!target || isSaving || isUploading) return;
    focusTargetRef.current = null;
    const el =
      target === "title"
        ? titleInputRef.current
        : target === "body"
          ? textareaRef.current
          : imageButtonRef.current;
    el?.focus();
  });

  function clearErrors() {
    setTitleError(null);
    setBodyError(null);
    setImageError(null);
    setSaveError(null);
  }

  /** A 422 is about the value the user typed; anything else is a failed save. */
  function isValidationError(err: unknown): err is APIError {
    return err instanceof APIError && err.status === 422;
  }

  // Auto-resize textarea
  useEffect(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${ta.scrollHeight}px`;
  }, [text]);


  function getPostFieldKey():
    | "x_post"
    | "linkedin_post"
    | "facebook_post"
    | "instagram_caption"
    | "blog_title" {
    if (campaign.platform_hint === "linkedin") return "linkedin_post";
    if (campaign.platform_hint === "facebook_page") return "facebook_post";
    if (campaign.platform_hint === "instagram") return "instagram_caption";
    if (campaign.platform_hint === "blog_full") return "blog_title";
    return "x_post";
  }

  async function handleSaveTitle() {
    const title = text.trim();
    clearErrors();
    if (!title) {
      setTitleError("Enter a title.");
      focusTargetRef.current = "title";
      return;
    }
    setIsSaving(true);
    try {
      await campaignsApi.patch(campaign.id, { blog_title: title });
      onUpdate({ blog_title: title });
      onClose();
    } catch (err: unknown) {
      if (isValidationError(err)) {
        setTitleError(err.message);
        focusTargetRef.current = "title";
      } else {
        setSaveError(
          err instanceof APIError ? err.message : "We could not save this title. Try again."
        );
      }
    } finally {
      setIsSaving(false);
    }
  }

  async function handleSave() {
    const postFieldKey = getPostFieldKey();
    if (isBlog) {
      await handleSaveTitle();
      return;
    }
    clearErrors();
    setIsSaving(true);
    const patchData: {
      x_post?: string;
      linkedin_post?: string;
      facebook_post?: string;
      instagram_caption?: string;
    } = { [postFieldKey]: text };
    try {
      onUpdate({ [postFieldKey]: text });
      await campaignsApi.patch(campaign.id, patchData);
      onClose();
    } catch (err: unknown) {
      onUpdate({ [postFieldKey]: postText });
      if (isValidationError(err)) {
        setBodyError(err.message);
        focusTargetRef.current = "body";
      } else {
        setSaveError(
          err instanceof APIError ? err.message : "We could not save this post. Try again."
        );
      }
    } finally {
      setIsSaving(false);
    }
  }

  async function handleFileSelect(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !activeClientId) return;
    clearErrors();
    if (file.size > MAX_FILE_BYTES) {
      setImageError("Choose an image under 5 MB.");
      focusTargetRef.current = "image";
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setIsUploading(true);
    const localUrl = URL.createObjectURL(file);
    setImagePreview(localUrl);
    try {
      const { image_url } = await roadmapsApi.uploadCampaignImage(
        campaign.id,
        activeClientId,
        file
      );
      setImagePreview(image_url);
      setImageAlt(postImageAlt({ ...campaign, image_alt: null }));
      // The upload replaces the image: the old (generated) alt no longer fits.
      onUpdate({ image_url, image_alt: null });
    } catch (err: unknown) {
      setImagePreview(campaign.image_url);
      setImageError(
        err instanceof APIError ? err.message : "The image did not upload. Try again."
      );
      focusTargetRef.current = "image";
    } finally {
      setIsUploading(false);
      URL.revokeObjectURL(localUrl);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  return (
    <div
      className="px-6 py-6 flex flex-col gap-5 max-md:flex-1"
      role="region"
      aria-label={`${readOnly ? "View" : "Edit"} ${platformLabel} post`}
      aria-busy={isSaving || isUploading || videoBusy}
    >
      {/* Published note: shown for all platforms in read-only mode */}
      {readOnly && (
        <p className="font-body text-xs text-graphite">This post has already been published.</p>
      )}

      {/* Blog: only the title is editable here (the full post is on the campaign page) */}
      {isBlog && (
        <Field id={titleInputId} label="Title" error={titleError}>
          <input
            ref={titleInputRef}
            type="text"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setTitleError(null);
            }}
            maxLength={300}
            disabled={readOnly}
            className={cn(
              "w-full bg-transparent font-body text-sm max-md:text-base text-ink",
              "border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink",
              "py-2 focus:outline-none transition-all",
              readOnly && "opacity-50 cursor-default"
            )}
          />
        </Field>
      )}

      {/* Text area: not shown for blog (only the title is edited here) */}
      {!isBlog && (
        <Field
          id={bodyInputId}
          label={`${platformLabel} post`}
          error={bodyError}
          counter={charLimit > 0 ? { value: text.length, max: charLimit } : undefined}
        >
          <textarea
            ref={textareaRef}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setBodyError(null);
            }}
            maxLength={charLimit > 0 ? charLimit : undefined}
            disabled={readOnly}
            className={cn(
              "w-full bg-transparent resize-none font-mono text-sm max-md:text-base text-ink leading-[1.7]",
              "border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink",
              "py-2 focus:outline-none transition-all",
              readOnly && "opacity-50 cursor-default"
            )}
            rows={4}
          />
        </Field>
      )}

      {/* Format and video: Post, Reel or Video for the lanes that take a video */}
      {offersFormats && (
        <PostVideoSection
          campaign={post}
          platformLabel={platformLabel}
          format={format}
          onFormatSaved={setFormat}
          editable={canEditMedia}
          lockedReason={mediaLockedReason(post, planStatus)}
          onUpdate={onUpdate}
          onBusyChange={setVideoBusy}
        />
      )}

      {/* Image section: hidden in read-only mode and for a Reel or Video */}
      {showImage && (
        <div>
          {imagePreview ? (
            <div className="flex flex-col gap-2">
              {imagePreview.startsWith("blob:") ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={imagePreview}
                  alt={imageAlt}
                  width={240}
                  className="w-full max-w-[240px] h-auto object-cover"
                  style={{ objectFit: "cover" }}
                />
              ) : (
                <Image
                  src={imagePreview}
                  alt={imageAlt}
                  width={240}
                  height={135}
                  className="w-full max-w-[240px] h-auto object-cover"
                  style={{ objectFit: "cover" }}
                />
              )}
              <Button
                ref={imageButtonRef}
                type="button"
                variant="secondary"
                onClick={() => fileInputRef.current?.click()}
                disabled={isUploading}
                className="text-xs self-start"
                aria-label="Replace image"
                aria-describedby={imageError ? imageErrorId : undefined}
              >
                {isUploading ? "Uploading..." : "Replace image"}
              </Button>
            </div>
          ) : (
            <Button
              ref={imageButtonRef}
              type="button"
              variant="secondary"
              onClick={() => fileInputRef.current?.click()}
              disabled={isUploading}
              className="text-xs"
              aria-label="Upload your own image"
              aria-describedby={imageError ? imageErrorId : undefined}
            >
              {isUploading ? "Uploading..." : "Upload your own image"}
            </Button>
          )}
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={handleFileSelect}
          />
          {imageError && <FieldError id={imageErrorId}>{imageError}</FieldError>}
        </div>
      )}

      {saveError && <InlineAlert tone="danger">{saveError}</InlineAlert>}

      {/* Footer: below md a full-width bar, sticky to the bottom of the
          full-screen editor and lifted above the keyboard by --kb-offset.
          `bottom` takes off the dialog panel's 1.5rem padding, as in Dialog. */}
      <div
        ref={isNarrow ? stickyFooterRef : undefined}
        data-post-edit-actions
        className={cn(
          "flex gap-2",
          "max-md:sticky max-md:bottom-[calc(var(--kb-offset,0px)-1.5rem)] max-md:z-10 max-md:mt-auto",
          "max-md:-mx-6 max-md:-mb-6 max-md:gap-3 max-md:p-4",
          "max-md:pb-[calc(1rem+env(safe-area-inset-bottom))]",
          "max-md:border-t max-md:border-ink max-md:bg-white"
        )}
      >
        {readOnly ? (
          <Button
            type="button"
            variant="secondary"
            onClick={onClose}
            className="text-xs max-md:flex-1 max-md:min-h-[44px]"
          >
            Close
          </Button>
        ) : (
          <>
            <Button
              type="button"
              variant="primary"
              onClick={handleSave}
              disabled={isSaving || isUploading || videoBusy}
              disabledReason={videoBusy && !isSaving && !isUploading ? KEEP_OPEN : undefined}
              className="text-xs max-md:flex-1 max-md:min-h-[44px]"
            >
              {isSaving ? "Saving..." : "Save changes"}
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={onClose}
              disabled={isSaving || isUploading || videoBusy}
              disabledReason={videoBusy && !isSaving && !isUploading ? KEEP_OPEN : undefined}
              className="text-xs max-md:flex-1 max-md:min-h-[44px]"
            >
              Cancel
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
