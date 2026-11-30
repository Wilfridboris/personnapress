"use client";

import { SlideViewer } from "@/components/campaigns/SlideViewer";
import type { DocumentContent } from "@/lib/types";

interface DocumentSlidePreviewProps {
  content: DocumentContent;
}

/**
 * Slide-by-slide preview of a LinkedIn Document (Story 28.11).
 *
 * Built from `content.title` (the cover) and `content.slides`, drawn as HTML
 * in the PDF's visual language (Story 28.9): paper page, graphite page label,
 * white card with an ink border and a hard 4px shadow, ink heading, a short
 * highlighter bar, then the body. No PDF is rasterised here; "Open the PDF"
 * stays the way to see the exact file. A long body may take more than one PDF
 * page, so the position counts preview pages (the cover, then one per slide), not PDF
 * pages.
 */
export function DocumentSlidePreview({ content }: DocumentSlidePreviewProps) {
  const slides = content.slides ?? [];
  const pages = [{ title: content.title, body: "", cover: true }, ...slides.map((s) => ({ ...s, cover: false }))];
  const total = pages.length;

  return (
    <SlideViewer
      // A new draft starts again at the cover.
      key={JSON.stringify(pages.map((p) => p.title))}
      label="LinkedIn Document slides"
      itemNoun="Page"
      count={total}
      renderSlide={(i) => {
        const page = pages[i];
        return (
          <div className="bg-paper border border-border p-4 sm:p-6" data-document-page={i + 1}>
            <p className="text-[11px] font-mono text-graphite mb-2">
              {page.cover ? "Cover" : `Slide ${i}`}
            </p>
            <div
              className={`min-h-[16rem] sm:min-h-[20rem] flex flex-col border-[1.5px] border-ink bg-white p-5 sm:p-8 shadow-[4px_4px_0px_#111111] ${page.cover ? "justify-end" : ""}`}
            >
              <p
                className={`text-ink text-balance break-words tracking-tight font-semibold ${page.cover ? "text-2xl sm:text-3xl" : "text-xl sm:text-2xl"}`}
              >
                {page.title}
              </p>
              <span className="block h-1.5 w-14 bg-highlighter my-4" aria-hidden="true" />
              {page.body && (
                <p className="text-sm sm:text-base text-ink whitespace-pre-wrap text-pretty break-words">
                  {page.body}
                </p>
              )}
            </div>
          </div>
        );
      }}
    />
  );
}
