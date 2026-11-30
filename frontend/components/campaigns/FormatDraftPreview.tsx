"use client";

import { AlertCircle } from "lucide-react";
import type { PostFormat, PollContent, PostValidation, ThreadContent } from "@/lib/types";
import { countChars, dangerThreshold, HARD_LIMITS } from "@/lib/platformLimits";

const X_LIMIT = HARD_LIMITS.x; // 280
const X_DANGER_THRESHOLD = dangerThreshold("x"); // 95% of 280 = 266

const POLL_DURATION_LABELS: Record<number, string> = {
  60: "1 hour",
  360: "6 hours",
  1440: "1 day",
  4320: "3 days",
  10080: "7 days",
};

// LinkedIn names its poll durations in its own terms (Story 28.8): one day,
// three days, one week, two weeks. The allowed set is enforced by the backend.
const LINKEDIN_POLL_DURATION_LABELS: Record<number, string> = {
  1440: "1 day",
  4320: "3 days",
  10080: "1 week",
  20160: "2 weeks",
};

export type PollPreviewPlatform = "x" | "linkedin";

function durationLabel(minutes: number, platform: PollPreviewPlatform = "x"): string {
  const labels = platform === "linkedin" ? LINKEDIN_POLL_DURATION_LABELS : POLL_DURATION_LABELS;
  if (labels[minutes]) return labels[minutes];
  if (minutes % 1440 === 0) {
    const days = minutes / 1440;
    return days === 1 ? "1 day" : `${days} days`;
  }
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return hours === 1 ? "1 hour" : `${hours} hours`;
  }
  return `${minutes} minutes`;
}

interface FormatDraftPreviewProps {
  format: Extract<PostFormat, "thread" | "poll">;
  content: ThreadContent | PollContent | Record<string, never> | null | undefined;
  /**
   * Pre-publish format validation for this leg (Story 27.8). When present and
   * invalid, its messages render inline below the draft. The frontend consumes
   * this from the post-formats query and never re-derives the rules.
   */
  validation?: PostValidation | null;
  /** Platform the poll publishes to; sets the duration wording (default X). */
  platform?: PollPreviewPlatform;
}

/**
 * Inline list of Phase 1 validation violations (Story 27.8).
 *
 * Paper Style inline-error idiom: text-danger, role="alert", aria-live="polite",
 * one line per message. Status is conveyed by text and a labelled icon, never by
 * color alone. Renders nothing when the leg is valid.
 */
function ValidationMessages({ validation }: { validation?: PostValidation | null }) {
  if (!validation || validation.valid || validation.messages.length === 0) {
    return null;
  }
  return (
    <ul
      role="alert"
      aria-live="polite"
      aria-label="Format validation issues"
      className="mt-3 space-y-1"
    >
      {validation.messages.map((message, i) => (
        <li key={i} className="flex items-start gap-2 text-sm text-danger text-pretty">
          <AlertCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{message}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Read-only render of a drafted X thread or poll (Story 27.7).
 *
 * Shape-only, no editing (editors are Story 27.11). Thread renders as ordered
 * posts with per-post character counts; poll renders question, options, and
 * duration. Paper Style throughout: rounded-none, bottom borders, mono labels.
 */
export function FormatDraftPreview({ format, content, validation, platform = "x" }: FormatDraftPreviewProps) {
  if (format === "thread") {
    const posts = (content as ThreadContent | undefined)?.posts ?? [];
    if (posts.length === 0) return null;
    return (
      <>
        <ol className="space-y-4" aria-label="Thread posts">
        {posts.map((post, i) => {
          const count = countChars("x", post.text);
          const atDanger = count >= X_DANGER_THRESHOLD;
          return (
            <li
              key={i}
              className="border border-ink p-3 shadow-[4px_4px_0px_#111111] bg-white"
            >
              <div className="flex items-baseline justify-between mb-1">
                <span className="text-xs font-mono uppercase tracking-widest text-graphite">
                  Post {i + 1} of {posts.length}
                </span>
                <span
                  className={`text-xs font-mono ${atDanger ? "text-danger" : "text-graphite"}`}
                >
                  {count} / {X_LIMIT}
                </span>
              </div>
              <p className="text-sm font-mono text-ink whitespace-pre-wrap text-pretty break-words">
                {post.text}
              </p>
            </li>
          );
        })}
        </ol>
        <ValidationMessages validation={validation} />
      </>
    );
  }

  const poll = content as PollContent | undefined;
  if (!poll?.question) return null;
  const hasDuration =
    typeof poll.duration_minutes === "number" && Number.isFinite(poll.duration_minutes);
  return (
    <>
    <div className="border border-ink p-3 shadow-[4px_4px_0px_#111111] bg-white space-y-3">
      <div>
        <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-1">
          Question
        </p>
        <p className="text-sm font-mono text-ink whitespace-pre-wrap text-pretty break-words">
          {poll.question}
        </p>
      </div>
      <div>
        <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-1">
          Options
        </p>
        <ul className="space-y-1" aria-label="Poll options">
          {(poll.options ?? []).map((option, i) => (
            <li
              key={i}
              className="text-sm font-mono text-ink border-b border-border py-1"
            >
              {option}
            </li>
          ))}
        </ul>
      </div>
      {hasDuration && (
        <div>
          <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-1">
            Duration
          </p>
          <p className="text-sm font-mono text-ink">{durationLabel(poll.duration_minutes, platform)}</p>
        </div>
      )}
    </div>
    <ValidationMessages validation={validation} />
    </>
  );
}
