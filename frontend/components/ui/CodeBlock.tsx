"use client";

import { useEffect, useId, useRef, useState, type ClipboardEvent, type Ref } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "./Button";
import { cn } from "@/lib/utils";

export interface CodeBlockProps {
  /** Visible, sentence case: "Server URL". */
  label: string;
  /** Shown and copied exactly as given. Never logged, stored or sent. */
  value: string;
  hint?: string;
  /** Words after "Copy" for screen readers. Default: the label with a lower-case first letter. */
  copyName?: string;
  /** Runs after the button copied the value, or the person copied all of it by hand. */
  onCopied?: () => void;
  copyButtonRef?: Ref<HTMLButtonElement>;
  className?: string;
}

export const COPIED_DURATION_MS = 2000;
export const COPY_BLOCKED_MESSAGE =
  "Your browser blocked the copy. The text is selected, so copy it with your keyboard or menu.";

/** `value` ties the result to what was copied, so a changed value starts over. */
interface CopyResult {
  kind: "copied" | "blocked";
  value: string;
  count: number;
}

function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

const unixLines = (text: string) => text.replace(/\r\n/g, "\n");

const LAYER = "col-start-1 row-start-1 inline-flex items-center justify-center gap-2";

/** A value to copy exactly, and one button that copies it (kit 4.15). */
export function CodeBlock({ label, value, hint, copyName, onCopied, copyButtonRef, className }: CodeBlockProps) {
  const labelId = useId();
  const codeRef = useRef<HTMLElement>(null);
  const [result, setResult] = useState<CopyResult | null>(null);
  const name = copyName ?? lowerFirst(label);
  const current = result?.value === value ? result : null;
  const copied = current?.kind === "copied";

  useEffect(() => {
    if (result?.kind !== "copied") return;
    const timer = setTimeout(() => setResult(null), COPIED_DURATION_MS);
    return () => clearTimeout(timer);
  }, [result]);

  function selectValue() {
    const code = codeRef.current;
    const selection = window.getSelection();
    if (!code || !selection) return;
    const range = document.createRange();
    range.selectNodeContents(code);
    selection.removeAllRanges();
    selection.addRange(range);
  }

  async function copy() {
    try {
      // Missing outside a secure context: the TypeError lands in the catch too.
      await navigator.clipboard.writeText(value);
    } catch {
      selectValue();
      setResult((last) => ({ kind: "blocked", value, count: (last?.count ?? 0) + 1 }));
      return;
    }
    setResult((last) => ({ kind: "copied", value, count: (last?.count ?? 0) + 1 }));
    onCopied?.();
  }

  /** Copied by hand: counts only when the selection holds the whole value. */
  function handleManualCopy(e: ClipboardEvent<HTMLElement>) {
    if (e.defaultPrevented) return;
    const selected = window.getSelection()?.toString() ?? "";
    if (!unixLines(selected).includes(unixLines(value))) return;
    // The way out the alert named has worked.
    setResult(null);
    onCopied?.();
  }

  return (
    <figure aria-labelledby={labelId} className={className} onCopy={handleManualCopy}>
      <figcaption id={labelId} className="mb-1 font-body text-label text-graphite">
        {label}
      </figcaption>
      <div className="flex flex-col gap-3 border border-border bg-paper-deep p-3 md:flex-row md:items-start md:justify-between">
        <pre className="min-w-0 whitespace-pre-wrap font-mono text-sm leading-[1.7] text-ink [overflow-wrap:anywhere] md:flex-1">
          <code ref={codeRef} translate="no">
            {value}
          </code>
        </pre>
        <Button
          ref={copyButtonRef}
          variant="secondary"
          size="sm"
          onClick={() => void copy()}
          className="shrink-0 max-md:w-full"
        >
          {/* Both labels share one cell, so the button keeps its width. */}
          <span className="inline-grid">
            <span className={cn(LAYER, copied && "invisible")} aria-hidden={copied || undefined}>
              <Copy className="size-4 shrink-0" aria-hidden="true" />
              Copy
            </span>
            <span className={cn(LAYER, !copied && "invisible")} aria-hidden={!copied || undefined}>
              <Check className="size-4 shrink-0" aria-hidden="true" />
              Copied
            </span>
          </span>
          {" "}
          <span className="sr-only">{name}</span>
        </Button>
      </div>
      {hint && <p className="mt-1 font-body text-xs text-graphite text-pretty">{hint}</p>}
      {current?.kind === "blocked" && (
        // The key makes a second refusal a new alert, so it is announced again.
        <p key={current.count} role="alert" className="mt-2 font-body text-sm text-danger text-pretty">
          {COPY_BLOCKED_MESSAGE}
        </p>
      )}
      {/* The no-break space changes the text, so a second copy is announced again. */}
      <span role="status" className="sr-only">
        {copied ? `Copied ${name}.${current.count % 2 === 0 ? "\u00A0" : ""}` : ""}
      </span>
    </figure>
  );
}
