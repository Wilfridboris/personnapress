"use client";

import { SlideViewer } from "@/components/campaigns/SlideViewer";
import type { DocumentContent } from "@/lib/types";

interface DocumentSlidePreviewProps {
  content: DocumentContent;
  /**
   * The Client name drawn on the PDF (`document.client_name`), shown as the
   * cover overline and in each slide's footer (the cover footer shows only
   * its label, like the PDF). Omitted when the PDF has none.
   */
  clientName?: string | null;
}

/**
 * Slide-by-slide preview of a LinkedIn Document (Story 28.11, layout polish).
 *
 * Built from `content.title` (the cover) and `content.slides`, drawn as HTML
 * in the PDF's visual language: paper page, white 4:5 card with an ink border
 * and a hard 4px shadow, SemiBold ink heading, a short highlighter bar, then
 * the body. Like the PDF, a slide's heading and body sit in the card's free
 * space with an upper bias (2 parts above, 3 below), the cover carries the
 * Client name as an overline with the title set low (2 parts above, 1
 * below) and a wider bar, and a footer row under the card shows the Client
 * name (not on the cover, which already shows it) and the page label. No PDF is rasterised here; "Open the PDF" stays the
 * way to see the exact file. A long body may take more than one PDF page, so
 * the position counts preview pages (the cover, then one per slide), not PDF
 * pages.
 */
export function DocumentSlidePreview({ content, clientName }: DocumentSlidePreviewProps) {
  const slides = content.slides ?? [];
  const pages = [{ title: content.title, body: "", cover: true }, ...slides.map((s) => ({ ...s, cover: false }))];
  const total = pages.length;
  const name = clientName?.trim() || null;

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
            <div className="mx-auto w-full max-w-md">
              <div
                className="aspect-[464/575] min-h-[16rem] sm:min-h-[20rem] flex flex-col border-[1.5px] border-ink bg-white p-5 sm:p-8 shadow-[4px_4px_0px_#111111]"
                data-document-card={page.cover ? "cover" : "slide"}
              >
                {page.cover && name && (
                  <p className="text-xs sm:text-sm text-graphite truncate" data-document-overline="">
                    {name}
                  </p>
                )}
                <div className="grow-2" aria-hidden="true" />
                <div className="shrink-0">
                  <p
                    className={`text-ink text-balance break-words tracking-tight font-semibold leading-tight ${page.cover ? "text-2xl sm:text-4xl" : "text-xl sm:text-2xl"}`}
                  >
                    {page.title}
                  </p>
                  <span
                    className={`block bg-highlighter my-4 ${page.cover ? "h-2 w-24" : "h-1.5 w-14"}`}
                    aria-hidden="true"
                  />
                  {page.body && (
                    <p className="text-sm sm:text-base text-ink whitespace-pre-wrap text-pretty break-words">
                      {page.body}
                    </p>
                  )}
                </div>
                <div className={page.cover ? "grow" : "grow-3"} aria-hidden="true" />
              </div>
              <div
                className="mt-3 flex items-baseline gap-4 text-[11px] text-graphite"
                data-document-footer=""
              >
                {name && !page.cover && <p className="min-w-0 truncate">{name}</p>}
                <p className="ml-auto shrink-0 font-mono">{page.cover ? "Cover" : `Slide ${i}`}</p>
              </div>
            </div>
          </div>
        );
      }}
    />
  );
}
