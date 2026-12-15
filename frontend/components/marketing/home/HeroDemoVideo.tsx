"use client";

import { useRef, useState, useSyncExternalStore } from "react";
import { Pause, Play } from "lucide-react";
import { HeroDemoPoster } from "./HeroDemoPoster";
import { FOCUS_RING } from "./ui";

const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

/** Old Safari (before 14) has only the deprecated addListener/removeListener. */
interface LegacyMediaQueryList {
  addListener?: (listener: () => void) => void;
  removeListener?: (listener: () => void) => void;
}

function subscribe(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(REDUCED_MOTION);
  if (typeof query.addEventListener === "function") {
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }
  const legacy = query as LegacyMediaQueryList;
  legacy.addListener?.(onChange);
  return () => legacy.removeListener?.(onChange);
}

function prefersReducedMotion(): boolean {
  if (typeof window.matchMedia !== "function") return false;
  return window.matchMedia(REDUCED_MOTION).matches;
}

/** The server cannot know the preference, so it renders the poster. */
function serverSnapshot(): boolean {
  return true;
}

/**
 * Muted, looping, inline autoplay video with a pause and play button. Under
 * reduced motion it shows the poster screenshot only. The poster is not
 * preloaded here: the video's own poster is what shows first.
 */
export function HeroDemoVideo({
  videoSrc,
  posterSrc,
  posterAlt,
}: {
  videoSrc: string;
  posterSrc: string;
  posterAlt: string;
}) {
  const reduced = useSyncExternalStore(subscribe, prefersReducedMotion, serverSnapshot);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [paused, setPaused] = useState(false);

  if (reduced) return <HeroDemoPoster posterSrc={posterSrc} posterAlt={posterAlt} />;

  function toggle() {
    const video = videoRef.current;
    if (!video) return;
    if (paused) {
      setPaused(false);
      // Autoplay policies can reject play(); the onPause handler keeps the button honest.
      void video.play()?.catch(() => setPaused(true));
    } else {
      setPaused(true);
      video.pause();
    }
  }

  return (
    <>
      <video
        ref={videoRef}
        src={videoSrc}
        poster={posterSrc}
        aria-label={posterAlt}
        muted
        loop
        playsInline
        autoPlay
        preload="metadata"
        onPlay={() => setPaused(false)}
        onPause={() => setPaused(true)}
        className="absolute inset-0 size-full object-contain"
      />
      <button
        type="button"
        onClick={toggle}
        aria-label={paused ? "Play demo video" : "Pause demo video"}
        className={`absolute bottom-3 right-3 inline-flex size-11 items-center justify-center border border-ink bg-paper text-ink hover:bg-highlighter transition-colors ${FOCUS_RING}`}
      >
        {paused ? <Play className="size-4" aria-hidden="true" /> : <Pause className="size-4" aria-hidden="true" />}
      </button>
    </>
  );
}
