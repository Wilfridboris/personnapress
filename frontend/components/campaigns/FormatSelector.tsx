"use client";

import { cn } from "@/lib/utils";
import type { PostFormat } from "@/lib/types";

const FORMAT_LABELS: Record<PostFormat, string> = {
  feed: "Feed",
  poll: "Poll",
  thread: "Thread",
};

interface FormatSelectorProps {
  platform: string;
  value: PostFormat;
  availableFormats: PostFormat[];
  locked: boolean;
  disabled?: boolean;
  onSelect: (format: PostFormat) => void;
}

/**
 * Paper-Style radiogroup for per-platform Post Format selection (Story 27.6).
 * Renders only when more than one format is available; disabled when the
 * platform's post is already published (locked) or while a change is pending.
 * Mirrors the approval-panel publish-mode radiogroup exactly.
 */
export function FormatSelector({
  platform,
  value,
  availableFormats,
  locked,
  disabled = false,
  onSelect,
}: FormatSelectorProps) {
  if (availableFormats.length <= 1) return null;

  const isDisabled = locked || disabled;

  return (
    <div className="mb-3">
      <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-2">
        Post format
      </p>
      <div
        role="radiogroup"
        aria-label={`Post format for ${platform}`}
        className="flex gap-2"
      >
        {availableFormats.map((format) => {
          const isSelected = value === format;
          return (
            <button
              key={format}
              type="button"
              role="radio"
              aria-checked={isSelected}
              disabled={isDisabled}
              onClick={() => !isDisabled && onSelect(format)}
              onKeyDown={(e) => {
                if (!isDisabled && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  onSelect(format);
                }
              }}
              className={cn(
                "flex-1 text-center px-3 py-2 border text-sm font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                isSelected
                  ? "bg-[#FFF1B8] border-[#111111] text-ink shadow-[4px_4px_0px_#111111]"
                  : "bg-white border-[#E5E5E5] text-graphite",
                isDisabled && "opacity-60 cursor-not-allowed"
              )}
            >
              {FORMAT_LABELS[format]}
            </button>
          );
        })}
      </div>
      {locked && (
        <p className="text-[12px] text-graphite mt-1">
          Format cannot change after publishing.
        </p>
      )}
    </div>
  );
}
