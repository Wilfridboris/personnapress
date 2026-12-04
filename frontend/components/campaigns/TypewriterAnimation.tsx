"use client";

import { useState, useEffect } from "react";
import { Loader2 } from "lucide-react";

interface TypewriterAnimationProps {
  statusMessages: string[];
  currentMessageIndex: number;
  onMessageComplete?: () => void;
}

export function TypewriterAnimation({
  statusMessages,
  currentMessageIndex,
  onMessageComplete,
}: TypewriterAnimationProps) {
  const [displayedText, setDisplayedText] = useState("");
  const [charIndex, setCharIndex] = useState(0);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);

  const message = statusMessages[currentMessageIndex] ?? "";

  // Detect prefers-reduced-motion on client only (avoids SSR mismatch)
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setPrefersReducedMotion(mq.matches);
    const handler = (e: MediaQueryListEvent) => setPrefersReducedMotion(e.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  // Reset character state when message changes
  useEffect(() => {
    setDisplayedText("");
    setCharIndex(0);
  }, [currentMessageIndex]);

  // Character-by-character reveal
  useEffect(() => {
    if (prefersReducedMotion) return;
    if (charIndex >= message.length) {
      // Fully revealed — hold 800ms then notify parent
      if (message.length > 0 && onMessageComplete) {
        const holdTimer = setTimeout(onMessageComplete, 800);
        return () => clearTimeout(holdTimer);
      }
      return;
    }
    const timer = setTimeout(() => {
      setDisplayedText(message.slice(0, charIndex + 1));
      setCharIndex((c) => c + 1);
    }, 35);
    return () => clearTimeout(timer);
  }, [charIndex, message, prefersReducedMotion, onMessageComplete]);

  return (
    <div className="flex flex-col items-center justify-center min-h-[400px] bg-paper px-8 py-12 max-md:px-4">
      {prefersReducedMotion ? (
        // Visible only: the status line below already announces each message.
        <p aria-hidden="true" className="flex items-center gap-2 font-mono text-sm text-graphite">
          <Loader2 className="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
          Generating...
        </p>
      ) : (
        <p
          aria-hidden="true"
          className="font-mono text-sm text-graphite leading-[1.7] whitespace-pre max-md:whitespace-pre-wrap max-md:break-words"
        >
          {displayedText}
          <span className="motion-safe:animate-caret-blink">▌</span>
        </p>
      )}

      {/* Screen-reader status line — announces each new message */}
      <p
        role="status"
        aria-live="polite"
        className="sr-only"
      >
        {message}
      </p>
    </div>
  );
}
