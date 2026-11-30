"use client";

import { CircleCheck, ExternalLink, FileText, RefreshCw } from "lucide-react";
import { FormatDraftingIndicator } from "@/components/campaigns/FormatDraftingIndicator";
import { DocumentSlidePreview } from "@/components/campaigns/DocumentSlidePreview";
import { PublishReadiness } from "@/components/campaigns/PublishReadiness";
import { useRegenerateDocument } from "@/hooks/useCampaignPostFormats";
import { APIError } from "@/lib/api";
import type { CampaignPostFormatState, DocumentContent } from "@/lib/types";

interface DocumentRenderPanelProps {
  campaignId: string;
  platform: string;
  formatState: CampaignPostFormatState;
  readOnly?: boolean;
  /** The format_generation job drafting or rendering this document, when one runs. */
  jobId: string | null;
  /** A regenerate request started a job; the parent tracks it like a format switch. */
  onJobStarted: (jobId: string) => void;
  /** The job settled (complete or failed); the parent clears it and refetches. */
  onJobSettled: (errorMessage?: string) => void;
}

const buttonClass =
  "inline-flex items-center gap-2 min-h-[44px] px-4 py-2 border border-ink text-sm font-medium transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed";

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function isDocumentContent(value: unknown): value is DocumentContent {
  return (
    !!value &&
    typeof value === "object" &&
    typeof (value as DocumentContent).title === "string" &&
    Array.isArray((value as DocumentContent).slides)
  );
}

/**
 * LinkedIn Document state (Story 28.9): drafting indicator, slide count, a
 * link to open the rendered PDF, and plain errors with a retry. Story 28.11
 * adds the slide-by-slide preview and the publish readiness verdict; the stale
 * sentence now comes from the API (`document.stale_message`).
 */
export function DocumentRenderPanel({
  campaignId,
  platform,
  formatState,
  readOnly = false,
  jobId,
  onJobStarted,
  onJobSettled,
}: DocumentRenderPanelProps) {
  const regenerate = useRegenerateDocument(campaignId);
  const render = formatState.document ?? null;
  const content = isDocumentContent(formatState.content) ? formatState.content : null;
  const working = !readOnly && !!jobId && (render?.status === "rendering" || !content);

  function start(redraft: boolean) {
    regenerate.mutate(
      { platform, redraft },
      {
        onSuccess: (data) => {
          if (data.job_id) onJobStarted(data.job_id);
        },
        onError: (err) => {
          const message =
            err instanceof APIError ? err.message : "The PDF could not be requested. Try again in a moment.";
          onJobSettled(message);
        },
      }
    );
  }

  if (working) {
    return (
      <FormatDraftingIndicator
        jobId={jobId as string}
        format="document"
        onComplete={() => onJobSettled()}
        onError={(message) => onJobSettled(message)}
      />
    );
  }

  const slideCount = content?.slides.length ?? render?.slide_count ?? 0;
  const showStale = !render?.published && render?.status === "ready" && !!render.stale;
  const staleMessage = showStale ? render?.stale_message ?? null : null;
  // The PDF state messages are already shown above; list only content rules.
  const otherMessages = (formatState.validation?.messages ?? []).filter(
    (m) => m !== render?.error && m !== "The PDF is still being created." && m !== staleMessage
  );
  const busy = regenerate.isPending;

  return (
    <div className="border border-border bg-white p-4 space-y-3" data-document-panel="">
      <div className="flex items-start gap-3">
        <FileText className="size-5 shrink-0 mt-0.5 text-graphite" aria-hidden="true" />
        <div className="min-w-0">
          <p className="text-sm font-medium text-ink break-words">
            {content?.title || "LinkedIn Document"}
          </p>
          <p className="text-xs font-mono text-graphite mt-1">
            {slideCount > 0 ? plural(slideCount, "slide", "slides") : "No slides yet"}
            {render?.status === "ready" && render.page_count
              ? `, ${plural(render.page_count, "PDF page", "PDF pages")} with the cover`
              : ""}
          </p>
        </div>
      </div>

      {content && content.slides.length > 0 && (
        <>
          {staleMessage && (
            <p className="text-sm text-graphite">
              This preview shows the current slides. The PDF was made from an earlier version.
            </p>
          )}
          <DocumentSlidePreview content={content} clientName={render?.client_name ?? null} />
        </>
      )}

      {render?.status === "ready" && render.url && (
        <a
          href={render.url}
          target="_blank"
          rel="noopener noreferrer"
          className={buttonClass}
        >
          <ExternalLink className="size-4" aria-hidden="true" />
          Open the PDF
          <span className="sr-only">(opens in a new tab)</span>
        </a>
      )}

      {!render?.published && render?.status !== "rendering" && (
        <PublishReadiness
          formatState={formatState}
          platformLabel="LinkedIn"
          formatTitle="LinkedIn Document"
          variant="summary"
          showFailure={false}
        />
      )}

      {render?.published && (
        <div className="space-y-2" data-document-published="">
          <p className="inline-flex items-center gap-2 text-sm font-medium text-ink">
            <CircleCheck className="size-4 shrink-0" aria-hidden="true" />
            Published on LinkedIn
          </p>
          {render.permalink && (
            <a
              href={render.permalink}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClass}
            >
              <ExternalLink className="size-4" aria-hidden="true" />
              View the post on LinkedIn
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          )}
        </div>
      )}

      {!render?.published && render?.publish_error && (
        <div role="alert" className="border-l-4 border-danger pl-3">
          <p className="text-sm font-medium text-danger">Publishing to LinkedIn failed</p>
          <p className="text-sm text-ink mt-1">{render.publish_error}</p>
        </div>
      )}

      {staleMessage && <p className="text-sm text-danger">{staleMessage}</p>}

      {render?.status === "ready" && (render.replaced_characters ?? 0) > 0 && (
        <p className="text-sm text-graphite">
          Some characters are not in the slide font and show as a question mark in the PDF.
        </p>
      )}

      {render?.status === "rendering" && (
        <p className="text-sm text-graphite" role="status">
          The PDF is being created.
        </p>
      )}

      {render?.status === "failed" && (
        <p role="alert" className="text-sm text-danger">
          {render.error || "The PDF could not be created. Try again in a moment."}
        </p>
      )}

      {otherMessages.length > 0 && (
        <ul className="text-sm text-danger list-disc pl-5 space-y-1">
          {otherMessages.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}

      {!readOnly && !render?.published && (
        <div className="flex flex-wrap gap-2">
          {(render?.status === "failed" || render?.stale) && (
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              onClick={() => start(!content)}
            >
              <RefreshCw className="size-4" aria-hidden="true" />
              Try again
            </button>
          )}
          {render?.status !== "rendering" && content && (
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              onClick={() => start(true)}
            >
              <RefreshCw className="size-4" aria-hidden="true" />
              Create new slides
            </button>
          )}
        </div>
      )}
    </div>
  );
}
