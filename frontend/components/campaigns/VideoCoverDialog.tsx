"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Film, ImagePlus, ImageUp, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { coverFrame } from "@/components/campaigns/VideoPreviewPlayer";
import { APIError } from "@/lib/api";
import { removeUnusedImages, useSetMediaSelection, useUploadCampaignMedia } from "@/hooks/useCampaignMedia";
import { readPostFormats, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { joinNames } from "@/lib/mediaTray";
import { selectionItems } from "@/lib/postDrafts";
import { cn } from "@/lib/utils";
import { isRemovedVideo, videoFailure } from "@/lib/videoAssets";
import {
  COVER_ACCEPT,
  COVER_UNREADABLE,
  CoverError,
  OTHER_POSTS_CHANGED,
  POSTS_NOT_READ,
  POST_OTHER_FORMAT,
  POST_OTHER_VIDEO,
  applyToAllHint,
  formatMoment,
  frameName,
  frameToCover,
  imageToCover,
  lastMoment,
  momentStep,
  otherVideoPosts,
  ownImageName,
  postName,
  shapeWarning,
  unreadableFile,
} from "@/lib/videoCover";
import type { CampaignPostFormatState, CampaignStatus, VideoAsset } from "@/lib/types";

export const FRAMES_UNPLAYABLE = "This browser cannot play this video, so it cannot show its frames. Use your own image.";
export const FRAMES_UNREACHABLE = "The video could not load, so its frames cannot show. Use your own image, or try again later.";
/** How long the video may take before the dialog says so. It can still arrive after that. */
export const FRAMES_WAIT_MS = 15_000;
const SAVE_FAILED = "The cover could not be saved. Try again.";
const POST_CHANGED = "It changed in the meantime, so it was left as it is.";
/** A shape this much wider or taller than the post's is worth a warning. */
const SHAPE_TOLERANCE = 0.03;
/** Some phones draw no frame at exactly 0, so the start is a hair later. */
const FIRST_FRAME_SECONDS = 0.001;

export interface VideoCoverDialogProps {
  campaignId: string;
  state: CampaignPostFormatState;
  /** The post's video, ready. */
  video: VideoAsset;
  /** The image of the saved cover, when Media lists it. */
  coverUrl: string | null;
  onClose: () => void;
  /** Every post took the cover: their names, this post first. */
  onSaved: (names: string[]) => void;
  /** Told once per save which posts it changed, with the Campaign status the server returned. */
  onPostsSaved: (platforms: string[], campaignStatus: CampaignStatus | null) => void;
}

/** A save that reached some posts and not others: what "Try again" still has to do. */
interface PartialSave {
  coverId: string;
  offset: number | null;
  done: string[];
  refused: { platform: string; name: string; reason: string }[];
}

const messageOf = (err: unknown) =>
  err instanceof APIError || err instanceof CoverError ? err.message : SAVE_FAILED;
const coverIsGone = (err: unknown) => err instanceof APIError && err.code === "COVER_NOT_IN_CAMPAIGN";
const isCropped = (shown: number | null, frame: number) =>
  shown !== null && Math.abs(shown / frame - 1) > SHAPE_TOLERANCE;

/**
 * Choose the cover of one video post (Story 36-8b): a frame of the video, or
 * an image of the customer's own; both choices stay while switching between
 * them. The cover shows in the post's shape. Saving reads the posts fresh,
 * makes a JPEG in the browser, uploads it to the Campaign's Media and sets it
 * on the post, and on the other video posts when asked. An image uploaded here
 * that no post ends up using is removed again. Mount it only while it is open,
 * keyed on the video.
 */
export function VideoCoverDialog({
  campaignId,
  state,
  video,
  coverUrl,
  onClose,
  onSaved,
  onPostsSaved,
}: VideoCoverDialogProps) {
  const uid = useId();
  const queryClient = useQueryClient();
  const name = postName(state);
  const savedMoment = state.cover_offset_ms ?? null;

  const [mode, setMode] = useState<"frame" | "image">(
    state.cover_media_id && savedMoment === null ? "image" : "frame",
  );
  const [moment, setMoment] = useState(savedMoment ?? 0);
  /** The slider was used: from then on the frame shows, not the saved cover image. */
  const [moved, setMoved] = useState(false);
  const [picked, setPicked] = useState<{ key: string; blob: Blob; url: string; name: string } | null>(null);
  const [frames, setFrames] = useState<"loading" | "ready" | "unplayable" | "unreachable">("loading");
  const [duration, setDuration] = useState(video.metadata?.duration_seconds ?? 0);
  const [videoRatio, setVideoRatio] = useState<number | null>(null);
  const [imageRatio, setImageRatio] = useState<number | null>(null);
  const [forAll, setForAll] = useState(false);
  const [reading, setReading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [partial, setPartial] = useState<PartialSave | null>(null);
  /** The server no longer has the saved cover's image, so it cannot be used again. */
  const [savedGone, setSavedGone] = useState(false);

  const videoRef = useRef<HTMLVideoElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const sliderRef = useRef<HTMLInputElement>(null);
  const imageButtonRef = useRef<HTMLButtonElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  /** Where to go next, while the video is still on its way to an earlier moment. */
  const nextMoment = useRef<number | null>(null);
  const pickCount = useRef(0);
  /** An image already in Media, so "Save cover" after a refusal never uploads it twice. */
  const uploaded = useRef<{ key: string; id: string } | null>(null);
  /** Every image this dialog uploaded: the ones no post uses are removed at the end. */
  const madeHere = useRef<string[]>([]);
  const alive = useRef(true);
  const savingNow = useRef(false);
  /** The button that switched the choice is gone after it: focus goes to the new choice. */
  const moveFocus = useRef(false);

  const upload = useUploadCampaignMedia(campaignId);
  const selection = useSetMediaSelection(campaignId);
  const { data: postsData } = useCampaignPostFormats(campaignId);
  const { data: videosData } = useCampaignVideos(campaignId);
  // A post whose video was deleted (Story 36-9) has nothing to put a cover on.
  const videos = (videosData?.items ?? []).filter((item) => !isRemovedVideo(item));
  const deletedIds = new Set((videosData?.items ?? []).filter(isRemovedVideo).map((item) => item.id));
  const othersOf = (posts: readonly CampaignPostFormatState[]) =>
    otherVideoPosts(
      posts.map((post) =>
        deletedIds.has(post.media_refs?.[0] ?? "") ? { ...post, media_refs: [] } : post,
      ),
      state.platform,
      new Set(videos.map((item) => item.id)),
    );
  const others = othersOf(postsData?.posts ?? []);

  const noFrames = frames === "unplayable" || frames === "unreachable";
  const showsImage = mode === "image" || noFrames;
  const savedUrl = savedGone ? null : coverUrl;
  const imageUrl = picked?.url ?? savedUrl;
  /** An image of the customer's own to go back to from the frames. */
  const hasOwnImage = !!picked || (!!savedUrl && savedMoment === null);
  /** The saved cover itself, until the slider moves: the same label never shows another frame. */
  const showsSavedFrame = !showsImage && savedMoment !== null && !moved && !!savedUrl;
  const step = momentStep(duration);
  const end = lastMoment(duration);
  const { ratio, style } = coverFrame(video, state.post_format, 18);
  const shownRatio = showsImage ? (imageUrl ? imageRatio : null) : videoRatio;

  /** The cover shown is the one the post already has. */
  const unchanged =
    !!state.cover_media_id && !savedGone && (showsImage ? !picked : savedMoment !== null && moment === savedMoment);
  const nothingChosen = showsImage && !imageUrl && !unchanged;
  const busy = saving || reading;
  const hintFor = (split: ReturnType<typeof othersOf>) =>
    applyToAllHint(split, video.id, unchanged ? state.cover_media_id : null);

  const croppedElsewhere = forAll
    ? others.takes.filter((post) => {
        const theirs = videos.find((item) => item.id === post.media_refs?.[0]) ?? null;
        return !!theirs && isCropped(shownRatio, coverFrame(theirs, post.post_format, 1).ratio);
      })
    : [];
  const shape = shapeWarning(
    showsImage ? "image" : "video",
    state.platform,
    isCropped(shownRatio, ratio),
    croppedElsewhere.map(postName),
  );

  // The picked image's address lives as long as the image is kept.
  const pickedUrl = picked?.url;
  useEffect(() => (pickedUrl ? () => URL.revokeObjectURL(pickedUrl) : undefined), [pickedUrl]);

  useEffect(() => {
    if (error || partial) errorRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [error, partial]);

  // A phone keeps a video in memory until its address is taken away. The effect
  // puts the address back, because Strict Mode runs the clean-up once too often.
  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    if (!el.getAttribute("src") && video.url) el.src = video.url;
    return () => {
      el.pause();
      el.removeAttribute("src");
      el.load();
    };
  }, [video.url]);

  // However the dialog ends, an image it uploaded and no post uses goes away.
  useEffect(() => {
    alive.current = true;
    const tidy = () => void removeUnusedImages(queryClient, campaignId, madeHere.current.splice(0));
    return () => {
      alive.current = false;
      if (!savingNow.current) tidy();
    };
  }, [queryClient, campaignId]);

  const waiting = mode === "frame" && frames === "loading";
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => setFrames("unreachable"), FRAMES_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [waiting]);

  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    const slider = sliderRef.current;
    (slider && !slider.disabled ? slider : imageButtonRef.current)?.focus();
  }, [mode]);

  /** Sends the video to a moment; while it is still seeking, only the last one asked for counts. */
  function seek(ms: number) {
    const el = videoRef.current;
    if (!el) return;
    if (el.seeking) nextMoment.current = ms;
    else el.currentTime = Math.max(FIRST_FRAME_SECONDS, ms / 1000);
  }

  function goToNextMoment() {
    const next = nextMoment.current;
    nextMoment.current = null;
    if (next !== null && videoRef.current) videoRef.current.currentTime = Math.max(FIRST_FRAME_SECONDS, next / 1000);
  }

  /** There is a picture to choose from. */
  function markReady() {
    const el = videoRef.current;
    if (el?.videoWidth && el.videoHeight) setFrames("ready");
  }

  function handleSeeked() {
    markReady();
    goToNextMoment();
  }

  /** What was chosen changed: an earlier refusal or half save is about something else. */
  function chooseAgain() {
    setError(null);
    setPartial(null);
  }

  function chooseMoment(ms: number) {
    const next = Math.min(end, Math.max(0, ms));
    chooseAgain();
    setMoved(true);
    setMoment(next);
    seek(next);
  }

  function handleLoadedMetadata() {
    const el = videoRef.current;
    if (!el) return;
    // Sound but no picture: the browser has no decoder for this video track.
    if (!el.videoWidth || !el.videoHeight) {
      setFrames("unplayable");
      return;
    }
    setVideoRatio(el.videoWidth / el.videoHeight);
    const known = video.metadata?.duration_seconds;
    // The shorter of the two, so a moment is never past the end the server knows.
    if (Number.isFinite(el.duration) && el.duration > 0) setDuration(known ? Math.min(known, el.duration) : el.duration);
    if (el.readyState >= 2) markReady();
    // Some phones draw no first frame until the video is sent somewhere.
    if (mode === "frame") seek(moment);
  }

  async function handleVideoError() {
    if (!video.url) return;
    const why = await videoFailure(video.url, videoRef.current?.error?.code);
    if (alive.current) setFrames(why);
  }

  async function pickImage(file: File) {
    pickCount.current += 1;
    const pick = pickCount.current;
    chooseAgain();
    setReading(true);
    try {
      const blob = await imageToCover(file);
      if (pick !== pickCount.current || !alive.current) return;
      setPicked({ key: `image-${pick}`, blob, url: URL.createObjectURL(blob), name: file.name });
      setMode("image");
    } catch (err) {
      if (pick !== pickCount.current) return;
      // The choice made before stays.
      const reason = err instanceof CoverError ? err.message : COVER_UNREADABLE;
      setError(reason === COVER_UNREADABLE ? unreadableFile(file.name, !!picked || !!state.cover_media_id) : reason);
    } finally {
      if (pick === pickCount.current) setReading(false);
    }
  }

  function showFrames() {
    chooseAgain();
    moveFocus.current = true;
    setMode("frame");
    // Hidden until now, a phone may hold no picture for it.
    if ((videoRef.current?.readyState ?? 0) >= 1) seek(moment);
  }

  function showOwnImage() {
    chooseAgain();
    moveFocus.current = true;
    setMode("image");
  }

  /** The chosen cover in the Campaign's Media: uploaded now, unless it already was. */
  async function coverInMedia(): Promise<string> {
    const key = `${video.id}:${showsImage ? (picked?.key ?? "") : `frame-${moment}`}`;
    if (uploaded.current?.key === key) return uploaded.current.id;
    let blob: Blob;
    if (showsImage) {
      if (!picked) throw new CoverError(COVER_UNREADABLE);
      blob = picked.blob;
    } else {
      const el = videoRef.current;
      if (!el) throw new CoverError(SAVE_FAILED);
      goToNextMoment();
      blob = await frameToCover(el);
    }
    const from = video.filename?.trim() || "the video";
    const item = await upload.mutateAsync({
      file: new File([blob], "cover.jpg", { type: "image/jpeg" }),
      alt: showsImage ? ownImageName(from) : frameName(moment, from),
    });
    uploaded.current = { key, id: item.id };
    madeHere.current.push(item.id);
    return item.id;
  }

  /** Sets the cover on one post as the server has it now; the Campaign status it answers. */
  async function putCover(post: CampaignPostFormatState, coverId: string, offset: number | null) {
    // A moment only means something in the video it was taken from.
    const sameVideo = post.media_refs?.[0] === video.id;
    try {
      const saved = await selection.mutateAsync({
        platform: post.platform,
        items: selectionItems(post),
        coverMediaId: coverId,
        ...(offset !== null && sameVideo ? { coverOffsetMs: offset } : {}),
      });
      // A post uses it now, so it stays in Media.
      madeHere.current = madeHere.current.filter((id) => id !== coverId);
      return saved?.campaign_status ?? null;
    } catch (err) {
      if (coverIsGone(err)) {
        uploaded.current = null;
        setSavedGone(true);
      }
      throw err;
    }
  }

  async function readPosts() {
    try {
      return (await readPostFormats(queryClient, campaignId)).posts;
    } catch {
      throw new CoverError(POSTS_NOT_READ);
    }
  }

  async function save() {
    if (busy) return;
    if (!partial && unchanged && !(forAll && others.takes.length > 0)) {
      onClose();
      return;
    }
    const el = videoRef.current;
    if (!partial && !showsImage && !unchanged && el && el.readyState < 2) {
      // A phone loads the picture of a video only after a tap: this is the tap.
      void Promise.resolve(el.play()).catch(() => undefined);
      el.pause();
      seek(moment);
    }
    setError(null);
    setSaving(true);
    savingNow.current = true;
    const changed: string[] = [];
    let status: CampaignStatus | null = null;
    try {
      const posts = await readPosts();
      const own = posts.find((post) => post.platform === state.platform);
      if (!own || own.post_format !== state.post_format) throw new CoverError(POST_OTHER_FORMAT);
      if (own.media_refs?.[0] !== video.id) throw new CoverError(POST_OTHER_VIDEO);
      const takes = othersOf(posts).takes;
      // Only what the line under the checkbox said is done.
      if (!partial && forAll && hintFor(othersOf(posts)) !== hintFor(others)) throw new CoverError(OTHER_POSTS_CHANGED);

      const offset = partial ? partial.offset : unchanged ? savedMoment : showsImage ? null : moment;
      const coverId = partial ? partial.coverId : unchanged ? (state.cover_media_id as string) : await coverInMedia();
      const done = partial ? [...partial.done] : [name];
      if (!partial && !(unchanged && own.cover_media_id === coverId)) {
        status = await putCover(own, coverId, offset);
        changed.push(state.platform);
      }
      const targets = partial
        ? partial.refused.map(({ platform, name: label }) => ({ platform, label }))
        : forAll
          ? takes.map((post) => ({ platform: post.platform, label: postName(post) }))
          : [];
      const refused: PartialSave["refused"] = [];
      for (const { platform, label } of targets) {
        const post = takes.find((take) => take.platform === platform);
        try {
          if (!post) throw new CoverError(POST_CHANGED);
          status = (await putCover(post, coverId, offset)) ?? status;
          changed.push(platform);
          done.push(label);
        } catch (err) {
          // Without its image the cover can go on no post at all.
          if (coverIsGone(err)) throw err;
          refused.push({ platform, name: label, reason: messageOf(err) });
        }
      }
      setPartial(refused.length > 0 ? { coverId, offset, done, refused } : null);
      if (refused.length === 0) onSaved(done);
    } catch (err) {
      if (coverIsGone(err)) setPartial(null);
      setError(messageOf(err));
    } finally {
      savingNow.current = false;
      setSaving(false);
      if (changed.length > 0) onPostsSaved(changed, status);
      if (!alive.current) void removeUnusedImages(queryClient, campaignId, madeHere.current.splice(0));
    }
  }

  return (
    <Dialog
      isOpen
      onClose={onClose}
      title={`Cover for ${name}`}
      size="lg"
      dismissible={!saving}
      className="md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto"
    >
      <div className={cn("flex flex-col gap-5", ratio < 1 && "sm:flex-row sm:gap-6")}>
        <div
          className={cn(
            "relative mx-auto w-full shrink-0 overflow-hidden border",
            showsImage && !imageUrl ? "border-dashed border-ink bg-paper" : "border-ink bg-ink",
            ratio < 1 && "sm:mx-0",
          )}
          style={style}
          data-cover-frame={showsImage ? "image" : showsSavedFrame ? "saved" : "frame"}
        >
          {/* The frames are read back from this element, so it asks for the file with permission to do so. */}
          <video
            ref={videoRef}
            src={video.url ?? undefined}
            crossOrigin="anonymous"
            muted
            playsInline
            preload={mode === "frame" ? "auto" : "metadata"}
            aria-label={`Frame at ${formatMoment(moment)}`}
            onLoadedMetadata={handleLoadedMetadata}
            onLoadedData={markReady}
            onSeeked={handleSeeked}
            onError={() => void handleVideoError()}
            className={cn("block size-full object-cover", showsImage && "hidden")}
          />
          {(showsImage || showsSavedFrame) && imageUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={showsSavedFrame ? (savedUrl ?? undefined) : imageUrl}
              alt={showsImage && picked ? `Your image: ${picked.name}` : "The cover now"}
              onLoad={(e) => {
                const { naturalWidth, naturalHeight } = e.currentTarget;
                setImageRatio(naturalWidth && naturalHeight ? naturalWidth / naturalHeight : null);
              }}
              className="absolute inset-0 block size-full object-cover"
            />
          ) : null}
          {showsImage && !imageUrl ? (
            <div className="flex size-full items-center justify-center">
              <ImagePlus className="size-6 text-ink" aria-hidden="true" />
            </div>
          ) : null}
          {waiting ? (
            <p
              role="status"
              className={cn(
                "absolute inset-x-0 bottom-0 flex items-center justify-center bg-paper p-3 text-center text-sm text-graphite",
                !showsSavedFrame && "top-0",
              )}
            >
              Loading the video.
            </p>
          ) : null}
        </div>

        <div className="min-w-0 flex-1 space-y-5">
          {noFrames ? (
            <InlineAlert tone="info" live>
              {frames === "unplayable" ? FRAMES_UNPLAYABLE : FRAMES_UNREACHABLE}
            </InlineAlert>
          ) : null}

          {showsImage ? null : (
            <div>
              <div className="mb-1 flex items-baseline justify-between gap-3">
                <label htmlFor={`${uid}-moment`} className="text-label text-graphite">
                  Choose a frame
                </label>
                <span className="text-sm text-ink tabular-nums" aria-hidden="true">
                  {formatMoment(moment)} of {formatMoment(duration * 1000)}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  iconOnly
                  variant="secondary"
                  iconStart={ChevronLeft}
                  aria-label="A little earlier"
                  disabled={frames !== "ready" || saving}
                  onClick={() => chooseMoment(moment - step)}
                />
                <input
                  ref={sliderRef}
                  id={`${uid}-moment`}
                  type="range"
                  min={0}
                  max={end}
                  step={step}
                  value={moment}
                  disabled={frames !== "ready" || saving}
                  aria-valuetext={`${formatMoment(moment)} of ${formatMoment(duration * 1000)}`}
                  onChange={(e) => chooseMoment(Number(e.target.value))}
                  className="h-11 w-full min-w-0 flex-1 cursor-pointer accent-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:cursor-not-allowed"
                />
                <Button
                  iconOnly
                  variant="secondary"
                  iconStart={ChevronRight}
                  aria-label="A little later"
                  disabled={frames !== "ready" || saving}
                  onClick={() => chooseMoment(moment + step)}
                />
              </div>
            </div>
          )}

          <div className="space-y-2">
            {/* Always here, so a screen reader hears the name of a newly chosen file. */}
            <p role="status" className="break-all text-sm text-ink empty:mb-0" data-chosen-image="">
              {showsImage && picked ? picked.name : null}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                ref={imageButtonRef}
                variant="secondary"
                size="sm"
                iconStart={ImageUp}
                loading={reading}
                loadingLabel="Reading image"
                disabled={saving}
                onClick={() => inputRef.current?.click()}
              >
                {hasOwnImage || (showsImage && imageUrl) ? "Use another image" : "Use your own image"}
              </Button>
              {mode === "image" && !noFrames ? (
                <Button variant="secondary" size="sm" iconStart={Film} disabled={busy} onClick={showFrames}>
                  Use a frame instead
                </Button>
              ) : null}
              {!showsImage && hasOwnImage ? (
                <Button variant="secondary" size="sm" iconStart={Undo2} disabled={busy} onClick={showOwnImage}>
                  Back to your image
                </Button>
              ) : null}
            </div>
            <p className="text-xs text-graphite">PNG, JPG or WEBP.</p>
            <input
              ref={inputRef}
              type="file"
              accept={COVER_ACCEPT}
              className="sr-only"
              tabIndex={-1}
              aria-hidden="true"
              data-testid="cover-image-input"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) void pickImage(file);
              }}
            />
          </div>

          {shape ? (
            <p className="text-sm text-graphite text-pretty" data-cover-cropped="">
              {shape}
            </p>
          ) : null}

          {others.takes.length > 0 ? (
            <div>
              <label className="flex cursor-pointer items-start gap-3 py-3 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={forAll}
                  disabled={saving}
                  aria-describedby={`${uid}-all-hint`}
                  onChange={(e) => {
                    chooseAgain();
                    setForAll(e.target.checked);
                  }}
                  className="mt-0.5 size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                />
                Use this cover for all video posts in this Campaign
              </label>
              <p id={`${uid}-all-hint`} className="-mt-2 pl-7 text-xs text-graphite text-pretty">
                {hintFor(others)}
              </p>
            </div>
          ) : null}
        </div>
      </div>

      {error || partial ? (
        // On a phone the buttons stick to the bottom: the message keeps clear of them.
        <div ref={errorRef} className="mt-5 max-md:pb-5">
          <InlineAlert tone="danger">
            {partial ? (
              <div className="space-y-1" data-cover-partial="">
                <p>
                  Saved on {joinNames(partial.done)}. Not saved on {joinNames(partial.refused.map((post) => post.name))}.
                </p>
                {partial.refused.map((post) => (
                  <p key={post.platform}>
                    {post.name}: {post.reason}
                  </p>
                ))}
              </div>
            ) : null}
            {error ? <p>{error}</p> : null}
          </InlineAlert>
        </div>
      ) : null}

      <div data-modal-actions className="mt-6 flex flex-wrap items-start justify-end gap-3">
        <Button variant="secondary" onClick={onClose} disabled={saving}>
          {partial ? "Close" : "Cancel"}
        </Button>
        <Button
          onClick={() => void save()}
          loading={saving}
          loadingLabel="Saving cover"
          disabled={reading || (!showsImage && frames !== "ready")}
          disabledReason={nothingChosen ? "Choose an image first." : undefined}
        >
          {partial ? "Try again" : "Save cover"}
        </Button>
      </div>
    </Dialog>
  );
}
