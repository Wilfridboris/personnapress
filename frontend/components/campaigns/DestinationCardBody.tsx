"use client";

import { CircleAlert, Info } from "lucide-react";
import { DestinationCardMedia } from "@/components/campaigns/DestinationCardMedia";
import { DocumentRenderPanel } from "@/components/campaigns/DocumentRenderPanel";
import { FormatDraftingIndicator } from "@/components/campaigns/FormatDraftingIndicator";
import { FormatDraftPreview } from "@/components/campaigns/FormatDraftPreview";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaFormatPreview } from "@/components/campaigns/MediaFormatPreview";
import { PollFields, PostTextField, ThreadFields } from "@/components/campaigns/PostTextFields";
import { VideoFormatPreview } from "@/components/campaigns/VideoFormatPreview";
import { FORMAT_LABELS } from "@/lib/formatHint";
import {
  hasCaption,
  savedCaption,
  savedPoll,
  savedThread,
  type FieldErrors,
  type PostDraft,
} from "@/lib/postDrafts";
import { usesMedia } from "@/lib/mediaPick";
import { isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, PollContent, ThreadContent } from "@/lib/types";
import type { RemovedField } from "@/hooks/usePostFormatDrafts";

export interface DestinationCardBodyProps {
  campaignId: string;
  platform: string;
  platformName: string;
  /** The platform's post-format state; absent while it loads or when it failed. */
  state?: CampaignPostFormatState;
  /** The Campaign cannot change now. */
  readOnly: boolean;
  /** The Campaign's own text for a Post, saved to the Campaign columns. */
  feed: { id: string; value: string; onChange: (value: string) => void };
  /** Instagram Post only: true when the Campaign has no featured image (and the formats loaded). */
  needsFeaturedImage?: boolean;
  /** Format text edits not saved yet. */
  draft?: PostDraft;
  errors?: FieldErrors;
  onDraft: (patch: PostDraft, field?: string, removed?: RemovedField) => void;
  /** Told whether this card's picker has a video upload waiting, which locks the format. */
  onVideoWaitingChange?: (waiting: boolean) => void;
  /** The ids of the Campaign's videos, to tell a video Story from an image Story. */
  videoIds: ReadonlySet<string>;
  /** The Thread, Poll or Document job being written, when one runs. */
  jobId: string | null;
  onJobStarted: (jobId: string) => void;
  onJobSettled: (errorMessage?: string) => void;
}

function hasContent(state: CampaignPostFormatState): boolean {
  return !!state.content && Object.keys(state.content).length > 0;
}

/**
 * The checks the backend reports for this post, until the ready line (s22)
 * replaces them. Only a one-line count is announced, so a refresh that
 * changes nothing is not read out again.
 */
function PublishChecks({ messages }: { messages: string[] }) {
  const count = messages.length;
  const summary = count === 0 ? "" : `${count} ${count === 1 ? "thing" : "things"} to fix before this can publish.`;
  return (
    <div className="space-y-1">
      <p className="sr-only" role="status">{summary}</p>
      {count > 0 ? <PublishCheckList messages={messages} /> : null}
    </div>
  );
}

function PublishCheckList({ messages }: { messages: string[] }) {
  return (
    <div className="space-y-1">
      <p className="text-label text-graphite">Before this can publish</p>
      <ul className="space-y-1">
        {messages.map((message) => (
          <li key={message} className="flex items-start gap-1.5 text-sm text-ink">
            <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-danger" aria-hidden="true" />
            {message}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The body of one destination card (kit 6.3, s21): its media, then its post
 * text. A Post edits the Campaign text; a media format its caption; a Thread
 * its parts; a Poll its question and choices. A Document keeps its panel.
 * A post that cannot change shows the format preview instead.
 */
export function DestinationCardBody({
  campaignId,
  platform,
  platformName,
  state,
  readOnly,
  feed,
  needsFeaturedImage = false,
  draft,
  errors = {},
  onDraft,
  onVideoWaitingChange,
  videoIds,
  jobId,
  onJobStarted,
  onJobSettled,
}: DestinationCardBodyProps) {
  const format = state?.post_format ?? "feed";
  const editable = !readOnly && !state?.locked;
  const idBase = `${platform}-${format}`;

  if (!state || format === "feed") {
    return (
      <div className="space-y-2">
        {needsFeaturedImage ? (
          <p className="flex items-center gap-1.5 text-xs text-graphite">
            <Info className="size-3.5 shrink-0" aria-hidden="true" />
            An Instagram post needs a featured image. Add one, or pick another format.
          </p>
        ) : null}
        <PostTextField
          id={feed.id}
          platform={platform}
          platformName={platformName}
          value={feed.value}
          onChange={feed.onChange}
          readOnly={readOnly}
        />
      </div>
    );
  }

  if (format === "document") {
    return (
      <DocumentRenderPanel
        campaignId={campaignId}
        platform={platform}
        formatState={state}
        readOnly={readOnly}
        jobId={jobId}
        onJobStarted={onJobStarted}
        onJobSettled={onJobSettled}
      />
    );
  }

  const checks = <PublishChecks messages={state.validation?.messages ?? []} />;

  if (format === "thread" || format === "poll") {
    const drafting = editable && !!jobId && !hasContent(state);
    if (drafting) {
      return (
        <FormatDraftingIndicator
          jobId={jobId as string}
          format={format}
          onComplete={() => onJobSettled()}
          onError={(message) => onJobSettled(message)}
        />
      );
    }
    if (!editable) {
      return hasContent(state) ? (
        <FormatDraftPreview
          format={format}
          platform={platform === "linkedin" ? "linkedin" : "x"}
          content={state.content as ThreadContent | PollContent}
          validation={state.validation}
        />
      ) : (
        <p className="text-sm text-graphite">No {FORMAT_LABELS[format]} is written yet.</p>
      );
    }
    return (
      <div className="space-y-4">
        {format === "thread" ? (
          <ThreadFields
            idBase={`${idBase}-part`}
            platform={platform}
            parts={draft?.thread ?? savedThread(state)}
            maxParts={state.format_limits?.find((entry) => entry.post_format === "thread")?.max_parts}
            onChange={(thread, field, removed) => onDraft({ thread }, field, removed)}
            errors={errors}
          />
        ) : (
          <PollFields
            idBase={idBase}
            platform={platform}
            poll={draft?.poll ?? savedPoll(state)}
            limits={state.format_limits?.find((entry) => entry.post_format === "poll")?.poll}
            onChange={(poll, field, removed) => onDraft({ poll }, field, removed)}
            errors={errors}
          />
        )}
        {checks}
      </div>
    );
  }

  if (usesMedia(format)) {
    if (!editable) {
      const selected = state.media_refs?.[0];
      const video = isSingleVideoPostFormat(format) || (format === "story" && !!selected && videoIds.has(selected));
      const Preview = video ? VideoFormatPreview : MediaFormatPreview;
      return (
        <Preview campaignId={campaignId} platform={platform} platformLabel={platformName} formatState={state} checks="full" />
      );
    }
    return (
      <div className="space-y-6">
        <DestinationCardMedia
          campaignId={campaignId}
          platformName={platformName}
          state={state}
          slides={draft?.slides ?? {}}
          onSlideChange={(id, value) => onDraft({ slides: { ...draft?.slides, [id]: value } }, `slide-${id}`)}
          errors={errors}
          onVideoWaitingChange={onVideoWaitingChange}
        />
        {hasCaption(state) ? (
          <PostTextField
            id={`${idBase}-caption`}
            platform={platform}
            platformName={platformName}
            value={draft?.caption ?? savedCaption(state)}
            onChange={(caption) => onDraft({ caption }, "caption")}
            error={errors.caption}
          />
        ) : null}
        {errors.general ? <InlineAlert tone="danger">{errors.general}</InlineAlert> : null}
        {checks}
      </div>
    );
  }

  return null;
}
