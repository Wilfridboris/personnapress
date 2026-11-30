"use client";

import { AlertCircle, AlertTriangle, CircleCheck, Info } from "lucide-react";
import type { CampaignPostFormatState } from "@/lib/types";

interface PublishReadinessProps {
  formatState: CampaignPostFormatState;
  /** Display name of the platform, e.g. "Instagram". */
  platformLabel: string;
  /** Display name of the post, e.g. "Instagram Carousel". */
  formatTitle: string;
  /**
   * `full` lists every check here. `summary` gives the verdict only, for a
   * surface that already lists the checks (and the "not available yet"
   * notice) below it: the editable Media Items manager and the Document panel.
   */
  variant?: "full" | "summary";
  /** False where the surface already shows the publish failure (the Document panel alert). */
  showFailure?: boolean;
}

const line = "flex items-start gap-1.5 text-sm text-ink";

/**
 * Plain-language publish readiness for one platform leg (Story 28.11).
 *
 * Reads `publish_ready`, `validation`, and the leg `status` (pending,
 * published, failed) from `GET /campaigns/{id}/post-formats`; it never
 * re-derives a rule. Status is carried by text and a labelled icon, never by
 * color alone.
 */
export function PublishReadiness({
  formatState,
  platformLabel,
  formatTitle,
  variant = "full",
  showFailure = true,
}: PublishReadinessProps) {
  if (formatState.status === "published") {
    return (
      <p className={line} data-readiness="published">
        <CircleCheck className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
        Published on {platformLabel}.
      </p>
    );
  }
  const failed = formatState.status === "failed";
  const failedNote = failed && showFailure ? (
    <p className={line} data-readiness-failed="">
      <AlertCircle className="size-4 shrink-0 mt-0.5 text-danger" aria-hidden="true" />
      The last attempt to publish on {platformLabel} did not succeed.
    </p>
  ) : null;

  if (formatState.publish_ready === false) {
    if (variant === "summary") return failedNote;
    return (
      <div className="space-y-1">
        {failedNote}
        <p className={line} data-readiness="unavailable">
          <Info className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          {formatTitle} publishing is not available yet.
        </p>
      </div>
    );
  }
  const validation = formatState.validation;
  if (!validation) return failedNote;

  let verdict;
  if (validation.valid) {
    verdict = (
      <p className={line} data-readiness="ready">
        <CircleCheck className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
        {failed
          ? `Every check for this ${formatTitle} passes, so it can be published again.`
          : `Ready to publish. Every check for this ${formatTitle} passes.`}
      </p>
    );
  } else if (variant === "summary" || validation.messages.length === 0) {
    verdict = (
      <p className={line} data-readiness="attention">
        <AlertCircle className="size-4 shrink-0 mt-0.5 text-danger" aria-hidden="true" />
        <span>
          <span className="font-medium">Needs attention before publishing.</span>
          {variant === "summary" && validation.messages.length > 0 ? " The checks are listed below." : ""}
        </span>
      </p>
    );
  } else {
    verdict = (
      <div data-readiness="attention">
        <p className={`${line} font-medium`}>
          <AlertCircle className="size-4 shrink-0 mt-0.5 text-danger" aria-hidden="true" />
          Needs attention before publishing
        </p>
        <ul className="mt-1 space-y-1 pl-6 list-disc" aria-label={`Checks before publishing on ${platformLabel}`}>
          {validation.messages.map((message, i) => (
            <li key={`${i}-${message}`} className="text-sm text-ink text-pretty break-words">
              {message}
            </li>
          ))}
        </ul>
      </div>
    );
  }
  // FN-8: non-blocking notes (for example a PNG on an Instagram Carousel or
  // Story) are shown next to the verdict and never change it.
  const warnings = validation.warnings ?? [];
  const warningList = warnings.length > 0 ? (
    <ul className="space-y-1" aria-label={`Notes before publishing on ${platformLabel}`} data-readiness-warnings="">
      {warnings.map((warning, i) => (
        <li key={`${i}-${warning}`} className={`${line} text-pretty break-words`}>
          <AlertTriangle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>
            <span className="sr-only">Note: </span>
            {warning}
          </span>
        </li>
      ))}
    </ul>
  ) : null;
  return (
    <div className="space-y-1">
      {failedNote}
      {verdict}
      {warningList}
    </div>
  );
}
