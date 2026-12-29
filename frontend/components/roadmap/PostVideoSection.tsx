"use client";

import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Upload, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { FitLine, fitFor } from "@/components/campaigns/videoFit";
import { APIError, campaignsApi } from "@/lib/api";
import { useCampaignMediaItems, useSetMediaSelection } from "@/hooks/useCampaignMedia";
import { postFormatsKey, readPostFormats, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { campaignVideosKey, useCampaignVideos } from "@/hooks/useCampaignVideos";
import { kindOfFile, useMediaTrayUploads } from "@/hooks/useMediaTrayUploads";
import { pickReason } from "@/lib/mediaPick";
import {
  VIDEO_KEPT_NOTICE,
  VIDEO_REMOVED_MESSAGE,
  isExpired,
  isRemovedVideo,
  videoDeletedLine,
  videoThumbState,
} from "@/lib/videoAssets";
import { COVER_REMOVED_IN_PLAN, TRIAL_PLANNED, coverSource, lostCover, switchLoses } from "@/lib/videoCover";
import type { PostFormat, VideoAsset } from "@/lib/types";
import {
  asFormatFit,
  formatName,
  lanePlatform,
  takesVideo,
  videoAlt,
  videoFormatsOf,
  type RoadmapPost,
  type RoadmapPostFit,
  type RoadmapPostVideo,
} from "./postFormat";

/** How often the video list is read while a new video is processing. */
const WAIT_POLL_MS = 3000;
/** How long a new video may take to become ready before the wait gives up. */
export const WAIT_LIMIT_MS = 10 * 60 * 1000;
export const KEEP_OPEN = "Keep this panel open until the video is ready.";
export const PROCESSING_FAILED = "The video did not finish processing. Try another video.";

export const FORMAT_LOCKED_REASON = "Format is locked while the video is processing.";

export interface PostVideoSectionProps {
  campaign: RoadmapPost;
  platformLabel: string;
  /** The active format, owned by the panel so it can show the image for a Post only. */
  format: string;
  onFormatSaved: (format: string) => void;
  /** False for published posts and for posts already scheduled. */
  editable: boolean;
  /** Why the format and video cannot change, shown when not editable. */
  lockedReason?: string;
  onUpdate: (updates: Partial<RoadmapPost>) => void;
  /** Told whether an upload or a save is running, so the panel can hold Save. */
  onBusyChange?: (busy: boolean) => void;
}

function toPostVideo(video: VideoAsset): RoadmapPostVideo {
  return {
    id: video.id,
    url: video.url,
    status: video.status,
    duration_seconds: video.metadata?.duration_seconds ?? null,
    width: video.metadata?.width ?? null,
    height: video.metadata?.height ?? null,
  };
}

function toPostFit(video: VideoAsset, platform: string, format: string): RoadmapPostFit | null {
  const fit = fitFor(video, platform, format);
  return fit ? { fits: fit.fits, messages: fit.messages, blocker: fit.blocker } : null;
}

/**
 * The week plan post's format and video (s40): a Format choice from the lane's
 * `video_formats`, and for a Reel or Video "Add a video" through the Campaign's
 * resumable upload, or one of this post's videos. The fit line and every
 * refusal are the backend's own words (`VideoAsset.fits`).
 */
export function PostVideoSection({
  campaign,
  platformLabel,
  format,
  onFormatSaved,
  editable,
  lockedReason,
  onUpdate,
  onBusyChange,
}: PostVideoSectionProps) {
  const uid = useId();
  const queryClient = useQueryClient();
  const platform = lanePlatform(campaign);
  const isVideo = takesVideo(format);
  const name = formatName(format);
  const options = videoFormatsOf(campaign).map((value) => ({ value, label: formatName(value) }));
  // A format set elsewhere (e.g. a Carousel from the Campaign page) is not one
  // of the lane's choices: say so and leave nothing checked.
  const offered = options.some((o) => o.value === format);
  const outsideNote = offered
    ? null
    : `This post uses ${formatName(format)}. Choose ${options.map((o) => o.label).join(" or ")}.`;

  const videosQuery = useCampaignVideos(campaign.id, isVideo);
  const videos = (videosQuery.data?.items ?? []).filter((v) => !isExpired(v));
  const selection = useSetMediaSelection(campaign.id);
  // The cover and the Trial Reel choice are made on the Campaign page: here they only show.
  const { data: postsData } = useCampaignPostFormats(campaign.id, isVideo);
  const post = isVideo ? postsData?.posts.find((p) => p.platform === platform && p.post_format === format) : undefined;
  // The image's name tells a frame of another video from an own image; a moment needs no name.
  const coverId = post && typeof post.cover_offset_ms !== "number" ? (post.cover_media_id ?? null) : null;
  const imagesQuery = useCampaignMediaItems(campaign.id, !!coverId);
  const cover = post ? coverSource(post, imagesQuery.data?.items.find((item) => item.id === coverId)?.alt) : null;

  // The chosen video: the server list's copy once loaded, the summary's before.
  const [selectedId, setSelectedId] = useState<string | null>(
    takesVideo(campaign.post_format ?? "feed") ? (campaign.video?.id ?? null) : null,
  );
  const [summaryVideo, setSummaryVideo] = useState<RoadmapPostVideo | null>(campaign.video ?? null);
  const [summaryFit, setSummaryFit] = useState<RoadmapPostFit | null>(campaign.fit ?? null);
  const [waitingId, setWaitingId] = useState<string | null>(null);
  const [switching, setSwitching] = useState(false);
  const [error, setError] = useState<{ title?: string; text: string } | null>(null);
  const [coverRemoved, setCoverRemoved] = useState(false);
  /** A format switch that takes the cover or the trial away, until it is confirmed. */
  const [pendingSwitch, setPendingSwitch] = useState<{ format: PostFormat; loses: string } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);

  // The shipped Media tray upload path, used for videos only. A week plan post
  // has no article, so `hasArticle: false` with `featuredPending: true` and a
  // no-op `onFeaturedChange` make sure an upload never touches the Campaign's
  // featured image (the image of the Post format, kept when switching back).
  const uploads = useMediaTrayUploads({
    campaignId: campaign.id,
    hasArticle: false,
    featuredUrl: null,
    featuredPending: true,
    videoLimits: videosQuery.data?.upload_limits,
    videoFormats: videosQuery.data?.formats ?? [],
    videos,
    onFeaturedChange: () => undefined,
    announce: setAnnouncement,
    onUploaded: (id, kind) => {
      if (kind === "video") setWaitingId(id);
    },
  });
  const videoUploads = uploads.uploads.filter((u) => u.kind === "video");
  const uploading = videoUploads.some((u) => u.state !== "failed" && !u.doneId);
  const busy = uploading || !!waitingId || selection.isPending || switching;

  const busyRef = useRef(onBusyChange);
  useEffect(() => {
    busyRef.current = onBusyChange;
  });
  useEffect(() => {
    busyRef.current?.(busy);
  }, [busy]);
  useEffect(() => () => busyRef.current?.(false), []);

  // While a new video processes, read the list until it says ready.
  useEffect(() => {
    if (!waitingId) return;
    const timer = window.setInterval(() => {
      void queryClient.invalidateQueries({ queryKey: campaignVideosKey(campaign.id) });
    }, WAIT_POLL_MS);
    return () => window.clearInterval(timer);
  }, [waitingId, queryClient, campaign.id]);

  function refreshPlan() {
    void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
    void queryClient.invalidateQueries({ queryKey: ["roadmap"] });
  }

  /** Puts the video in the post, or refuses it with the backend's reason. */
  function choose(video: VideoAsset) {
    setError(null);
    setCoverRemoved(false);
    const reason = pickReason(
      { platform, format: format as PostFormat, limits: null, selectedCount: 0 },
      { kind: "video", video, selected: false },
    );
    if (reason) {
      setError({ title: `This video cannot go in the ${platformLabel} ${name}.`, text: reason });
      setAnnouncement(`The video was not added. ${reason}`);
      return;
    }
    selection.mutate(
      { platform, items: [{ media_item_id: video.id }] },
      {
        onSuccess: (saved) => {
          if (post) setCoverRemoved(lostCover(post, saved));
          const postVideo = toPostVideo(video);
          const fit = toPostFit(video, platform, format);
          setSelectedId(video.id);
          setSummaryVideo(postVideo);
          setSummaryFit(fit);
          onUpdate({ video: postVideo, fit });
          setAnnouncement(`The video is in the ${platformLabel} ${name}.`);
          refreshPlan();
        },
        onError: (err) =>
          setError({ text: err instanceof APIError ? err.message : "The video could not be added. Try again." }),
      },
    );
  }

  // A new upload joins the post once the server lists it as ready. The wait
  // ends with a message when the video is listed and then gone, reports a
  // status other than pending or ready, or is not ready within the limit.
  const waitingVideo = waitingId ? videos.find((v) => v.id === waitingId) : undefined;
  // The id of the waiting video once the list has shown it (set while rendering).
  const [seenId, setSeenId] = useState<string | null>(null);
  if (waitingVideo && seenId !== waitingId) setSeenId(waitingId);
  const waitOutcome: "ready" | "failed" | null = !waitingId
    ? null
    : waitingVideo?.status === "ready"
      ? "ready"
      : (waitingVideo && waitingVideo.status !== "pending") ||
          (!waitingVideo && seenId === waitingId && videosQuery.isSuccess && !videosQuery.isFetching)
        ? "failed"
        : null;
  const [timedOut, setTimedOut] = useState(false);
  useEffect(() => {
    if (!waitingId) return;
    const timer = window.setTimeout(() => setTimedOut(true), WAIT_LIMIT_MS);
    return () => window.clearTimeout(timer);
  }, [waitingId]);
  const outcome = waitOutcome ?? (timedOut && waitingId ? "failed" : null);
  useEffect(() => {
    if (!outcome) return;
    const video = waitingVideo;
    /* eslint-disable react-hooks/set-state-in-effect */
    setWaitingId(null);
    setTimedOut(false);
    if (outcome === "ready" && video) {
      choose(video);
    } else {
      setError({ text: PROCESSING_FAILED });
      setAnnouncement(PROCESSING_FAILED);
    }
    /* eslint-enable react-hooks/set-state-in-effect */
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outcome]);

  async function switchFormat(next: PostFormat, confirmed = false) {
    if (next === format || busy || !editable) return;
    setError(null);
    setCoverRemoved(false);
    setSwitching(true);
    try {
      if (isVideo && !confirmed) {
        // As the server has the post now: its cover may have been chosen on the Campaign page.
        const now = await readPostFormats(queryClient, campaign.id).then(
          ({ posts }) => posts.find((p) => p.platform === platform),
          () => post,
        );
        const loses = switchLoses(now);
        if (loses) {
          setPendingSwitch({ format: next, loses });
          return;
        }
      }
      const state = await campaignsApi.setPostFormat(campaign.id, platform, next);
      const ref = takesVideo(next) ? (state.media_refs?.[0] ?? null) : null;
      setSelectedId(ref);
      setSummaryVideo(null);
      setSummaryFit(null);
      onFormatSaved(next);
      // The server sends the new format's video and fit with the plan refetch.
      onUpdate({ post_format: next, video: null, fit: null });
      setAnnouncement(`Format changed to ${formatName(next)}.`);
      refreshPlan();
    } catch (err) {
      setError({ text: err instanceof APIError ? err.message : "The format did not change. Try again." });
    } finally {
      setSwitching(false);
    }
  }

  function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (!file) return;
    setError(null);
    if (kindOfFile(file, videosQuery.data?.upload_limits) !== "video") {
      setError({ text: "Choose a video file." });
      return;
    }
    uploads.addFiles([file]);
  }

  const listed = selectedId ? videos.find((v) => v.id === selectedId) : undefined;
  const shownVideo: RoadmapPostVideo | null = listed
    ? toPostVideo(listed)
    : selectedId && summaryVideo?.id === selectedId
      ? summaryVideo
      : null;
  const shownFit = listed ? fitFor(listed, platform, format) : asFormatFit(summaryFit, platform, format);
  // A deleted video cannot be used again, so it is no choice.
  const others = videos.filter((v) => v.id !== selectedId && v.id !== waitingId && !isRemovedVideo(v));
  const limits = videosQuery.data?.upload_limits;
  const accept = limits ? [...limits.mime_types, ...limits.extensions].join(",") : "video/mp4,video/quicktime,.mp4,.mov";

  const formatLocked = !editable ? lockedReason : busy ? FORMAT_LOCKED_REASON : undefined;

  return (
    <section aria-labelledby={`${uid}-format`} className="flex flex-col gap-4" data-post-video-section>
      <p className="sr-only" role="status" aria-live="polite">
        {announcement}
      </p>
      <h3 id={`${uid}-format`} className="sr-only">
        Format and video
      </h3>
      {outsideNote && <p className="text-sm text-ink">{outsideNote}</p>}
      <ChoiceGroup
        label="Format"
        labelSuffix={`for the ${platformLabel} post`}
        layout="segmented"
        options={options}
        value={offered ? (format as PostFormat) : null}
        onChange={(value) => void switchFormat(value)}
        disabled={!!formatLocked}
        disabledReason={formatLocked}
      />

      {isVideo && (
        <div className="flex flex-col gap-3">
          <h4 className="text-label text-graphite">Video</h4>
          {shownVideo ? (
            <div className="flex items-start gap-3" data-selected-video={shownVideo.id}>
              <MediaThumb
                kind="video"
                alt={videoAlt(campaign, platformLabel)}
                index={1}
                total={1}
                size="md"
                state={videoThumbState(shownVideo.status)}
                durationSeconds={shownVideo.duration_seconds ?? null}
              />
              <div className="min-w-0 flex-1 space-y-1">
                {listed?.filename ? <p className="break-all text-sm text-ink">{listed.filename}</p> : null}
                {shownVideo.status === "removed" ? (
                  <p className="text-sm text-ink text-pretty">
                    {editable ? VIDEO_REMOVED_MESSAGE : videoDeletedLine(listed?.removed_at)}
                  </p>
                ) : (
                  <FitLine fit={shownFit} formatLabel={name} />
                )}
              </div>
            </div>
          ) : selectedId && videosQuery.isPending ? (
            <p role="status" className="text-sm text-graphite">Loading the video.</p>
          ) : selectedId && videosQuery.isError ? (
            <p className="text-sm text-ink">The video did not load. Close this panel and open it again.</p>
          ) : (
            <p className="text-sm text-graphite">No video chosen for this {name} yet.</p>
          )}
          {shownVideo && (post?.trial || cover) ? (
            <div className="space-y-1 text-sm text-graphite text-pretty" data-post-video-choices="">
              {post?.trial ? <p>Posts as a Trial Reel. {TRIAL_PLANNED[post.trial]}</p> : null}
              {cover ? <p>Cover: {cover}</p> : null}
            </div>
          ) : null}
          {coverRemoved ? (
            <InlineAlert tone="info" live>
              {COVER_REMOVED_IN_PLAN}
            </InlineAlert>
          ) : null}

          {videoUploads.map((u) => (
            <div key={u.key} className="flex items-start gap-3" data-video-upload={u.state}>
              <MediaThumb
                kind="video"
                alt={u.file.name}
                labelled
                index={1}
                total={1}
                size="sm"
                state={u.state === "failed" ? "failed" : u.state === "processing" || u.doneId ? "processing" : "uploading"}
                progress={u.progress}
              />
              <div className="min-w-0 flex-1 space-y-1">
                <p className="break-all text-sm text-ink">{u.file.name}</p>
                {u.state === "failed" ? (
                  <p className="text-xs text-danger">{u.error}</p>
                ) : (
                  <p className="text-xs text-graphite">
                    {u.state === "uploading" && !u.doneId
                      ? `Uploading${u.progress !== null ? `, ${u.progress}%` : ""}. ${KEEP_OPEN}`
                      : `Processing the video. ${KEEP_OPEN}`}
                  </p>
                )}
              </div>
              {u.state === "failed" ? (
                <Button variant="quiet" size="sm" iconStart={X} onClick={() => uploads.dismiss(u.key)}>
                  Dismiss<span className="sr-only">{`: ${u.file.name}`}</span>
                </Button>
              ) : u.state === "uploading" && !u.doneId ? (
                <Button variant="quiet" size="sm" iconStart={X} onClick={() => uploads.cancel(u.key)}>
                  Cancel upload<span className="sr-only">{`: ${u.file.name}`}</span>
                </Button>
              ) : null}
            </div>
          ))}
          {waitingId && !videoUploads.some((u) => u.doneId === waitingId) ? (
            <p className="text-xs text-graphite">Processing the video. {KEEP_OPEN}</p>
          ) : null}

          {editable && (
            <>
              <Button
                variant="secondary"
                size="sm"
                iconStart={Upload}
                className="self-start"
                onClick={() => fileInputRef.current?.click()}
                disabled={busy}
                disabledReason={busy ? "Wait for the current video to finish." : undefined}
                aria-describedby={`${uid}-kept`}
              >
                Add a video
              </Button>
              <p id={`${uid}-kept`} className="text-sm text-ink text-pretty">{VIDEO_KEPT_NOTICE}</p>
              <input
                ref={fileInputRef}
                type="file"
                accept={accept}
                className="sr-only"
                tabIndex={-1}
                aria-hidden="true"
                onChange={onFile}
                data-testid="post-video-input"
              />
              {others.length > 0 && (
                <div className="space-y-2">
                  <h5 className="text-label text-graphite">Or use one of this post&apos;s videos</h5>
                  <ul className="space-y-2">
                    {others.map((video, i) => {
                      const reason = pickReason(
                        { platform, format: format as PostFormat, limits: null, selectedCount: 0 },
                        { kind: "video", video, selected: false },
                      );
                      const label = video.filename?.trim() || `Video ${i + 1}`;
                      return (
                        <li key={video.id} className="flex flex-wrap items-start gap-3 border border-border bg-white p-2">
                          <MediaThumb
                            kind="video"
                            alt={label}
                            labelled
                            index={i + 1}
                            total={others.length}
                            size="sm"
                            state={videoThumbState(video.status)}
                            durationSeconds={video.metadata?.duration_seconds ?? null}
                          />
                          <div className="min-w-0 flex-1 space-y-1">
                            <p className="break-all text-sm text-ink">{label}</p>
                            <FitLine fit={fitFor(video, platform, format)} formatLabel={name} />
                          </div>
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => choose(video)}
                            disabled={busy || !!reason}
                            disabledReason={reason ?? undefined}
                          >
                            Use this video<span className="sr-only">{`: ${label}`}</span>
                          </Button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {error && (
        <InlineAlert tone="danger" title={error.title}>
          {error.text}
        </InlineAlert>
      )}

      {/* In the body: this panel is moved by a transform, which would hold a dialog inside it. */}
      {pendingSwitch
        ? createPortal(
            <ConfirmDialog
              isOpen
              onClose={() => setPendingSwitch(null)}
              onConfirm={() => {
                setPendingSwitch(null);
                void switchFormat(pendingSwitch.format, true);
              }}
              title={`Switch the ${platformLabel} format?`}
              description={pendingSwitch.loses}
              confirmLabel="Switch format"
            />,
            document.body,
          )
        : null}
    </section>
  );
}
