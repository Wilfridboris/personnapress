"use client";

import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import type { PostFormat } from "@/lib/types";

export const FORMAT_LABELS: Record<PostFormat, string> = {
  feed: "Feed",
  poll: "Poll",
  thread: "Thread",
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
  document: "Document",
  reel: "Reel",
  video: "Video",
};

interface FormatSelectorProps {
  platform: string;
  /** Spoken platform name for the radiogroup label, e.g. "Facebook". Defaults to `platform`. */
  platformLabel?: string;
  value: PostFormat;
  availableFormats: PostFormat[];
  locked: boolean;
  disabled?: boolean;
  /**
   * True while this platform's post is publishing: the server refuses a format
   * change until it finishes, so the choice is disabled with a hint saying why.
   */
  publishing?: boolean;
  /**
   * Formats the platform can publish today (Story 28.2). Any other available
   * format shows "Publishing soon". When omitted, every format is publishable.
   */
  publishableFormats?: PostFormat[];
  onSelect: (format: PostFormat) => void;
}

/**
 * Paper-Style radiogroup for per-platform Post Format selection (Story 27.6),
 * built on the kit ChoiceGroup (segmented). Renders only when more than one
 * format is available; disabled when the platform's post is already published
 * (locked), while it is publishing, or while a change is pending. Arrow keys
 * move focus only; Enter, Space or a click chooses, so passing over a format
 * never saves it or starts a draft.
 */
export function FormatSelector({
  platform,
  platformLabel,
  value,
  availableFormats,
  locked,
  disabled = false,
  publishing = false,
  publishableFormats,
  onSelect,
}: FormatSelectorProps) {
  if (availableFormats.length <= 1) return null;

  const options: ChoiceOption<PostFormat>[] = availableFormats.map((format) => ({
    value: format,
    label: FORMAT_LABELS[format],
    hint:
      publishableFormats !== undefined && !publishableFormats.includes(format)
        ? "Publishing soon"
        : undefined,
  }));

  const reason = locked
    ? "Format cannot change after publishing."
    : publishing
      ? "Format cannot change while this post is publishing."
      : disabled
        ? "Saving the format."
        : undefined;

  return (
    <ChoiceGroup
      className="mb-3"
      label="Post format"
      labelSuffix={`for ${platformLabel ?? platform}`}
      layout="segmented"
      options={options}
      value={availableFormats.includes(value) ? value : null}
      onChange={onSelect}
      disabled={locked || publishing || disabled}
      disabledReason={reason}
      instructions="Use the arrow keys to move between formats, then press Enter or Space to choose."
    />
  );
}
