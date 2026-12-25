"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

interface FaqItem {
  question: string;
  answer: string;
}

/**
 * The answer panel. Always in the HTML so search and answer engines can read
 * every answer. While closed it is `hidden="until-found"`, so the browser's
 * find-in-page can match the text and open the panel through `beforematch`.
 * React types `hidden` as a boolean, so the until-found value is set through the ref.
 */
function FaqPanel({
  id,
  isOpen,
  onReveal,
  children,
}: {
  id: string;
  isOpen: boolean;
  onReveal: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const onRevealRef = useRef(onReveal);

  useEffect(() => {
    onRevealRef.current = onReveal;
  });

  useEffect(() => {
    const el = ref.current;
    if (!el || isOpen) return;
    el.setAttribute("hidden", "until-found");
    const handle = () => onRevealRef.current();
    el.addEventListener("beforematch", handle);
    return () => el.removeEventListener("beforematch", handle);
  }, [isOpen]);

  return (
    <div ref={ref} id={id} data-faq-panel hidden={!isOpen} className="px-8 pb-6">
      {children}
    </div>
  );
}

/**
 * Without JavaScript no button works, so every answer shows. The base styles
 * hide `[hidden]` with `!important` inside a cascade layer, and among
 * `!important` rules an earlier layer wins: `theme` is Tailwind's first.
 */
const NO_SCRIPT_CSS = "@layer theme{[data-faq-panel][hidden]{display:block!important}}";

export function FaqAccordion({ items }: { items: FaqItem[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const baseId = useId();

  return (
    <div className="divide-y divide-border border border-border">
      <noscript>
        <style dangerouslySetInnerHTML={{ __html: NO_SCRIPT_CSS }} />
      </noscript>
      {items.map(({ question, answer }, i) => {
        const panelId = `${baseId}-panel-${i}`;
        const isOpen = open === question;
        return (
          <div key={question}>
            <button
              type="button"
              onClick={() => setOpen(isOpen ? null : question)}
              className="w-full flex items-center justify-between px-8 py-6 text-left hover:bg-highlighter transition-colors group"
              aria-expanded={isOpen}
              aria-controls={panelId}
            >
              <span className="font-display text-lg font-bold text-ink text-balance pr-4">
                {question}
              </span>
              <ChevronDown
                className={`size-5 text-graphite shrink-0 transition-transform ${
                  isOpen ? "rotate-180" : ""
                }`}
                aria-hidden="true"
              />
            </button>
            <FaqPanel id={panelId} isOpen={isOpen} onReveal={() => setOpen(question)}>
              <p className="text-graphite leading-relaxed text-pretty">
                {answer}
              </p>
            </FaqPanel>
          </div>
        );
      })}
    </div>
  );
}
