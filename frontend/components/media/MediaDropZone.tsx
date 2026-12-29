"use client";

import { useId, useRef, useState, type DragEvent } from "react";
import { ImagePlus, Upload } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { MEDIA_ACCEPT } from "@/hooks/useMediaStaging";
import { MAX_STAGED_IMAGES, MAX_STAGED_VIDEOS } from "@/lib/mediaStagingSession";
import { cn } from "@/lib/utils";
import { VIDEO_KEPT_NOTICE } from "@/lib/videoAssets";

export interface MediaDropZoneProps {
  onFiles: (files: File[]) => void;
  className?: string;
}

export const DROP_ZONE_RULES = `JPEG, PNG or WebP images up to 5 MB, and MP4 or MOV videos. Up to ${MAX_STAGED_IMAGES} images and ${MAX_STAGED_VIDEOS} videos.`;

/** Drop files here, or "Choose files" (kit 5.3 step 1). The whole zone takes the drop. */
export function MediaDropZone({ onFiles, className }: MediaDropZoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const rulesId = useId();
  const keptId = useId();

  function onDragOver(e: DragEvent<HTMLElement>) {
    // Always take the drop, so the browser never opens the file instead.
    e.preventDefault();
    setDragging(true);
  }

  function onDragLeave(e: DragEvent<HTMLElement>) {
    const next = e.relatedTarget as Node | null;
    if (next && e.currentTarget.contains(next)) return;
    setDragging(false);
  }

  function onDrop(e: DragEvent<HTMLElement>) {
    e.preventDefault();
    setDragging(false);
    const files = Array.from(e.dataTransfer?.files ?? []);
    if (files.length) onFiles(files);
  }

  return (
    <div
      data-media-drop-zone=""
      data-dragging={dragging || undefined}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={cn(
        "flex flex-col items-center gap-3 border border-dashed border-ink px-6 py-10 text-center transition-colors duration-100 motion-reduce:transition-none",
        dragging ? "bg-highlighter" : "bg-paper-deep",
        className,
      )}
    >
      <ImagePlus className="size-8 text-ink" aria-hidden="true" />
      <p className="font-heading text-xl text-ink text-balance">Add a video or images</p>
      <p id={rulesId} className="max-w-md text-sm text-graphite text-pretty">
        Drop files here or choose them. {DROP_ZONE_RULES}
      </p>
      <p id={keptId} className="max-w-md text-sm text-ink text-pretty">
        {VIDEO_KEPT_NOTICE}
      </p>
      <Button
        variant="secondary"
        iconStart={Upload}
        onClick={() => inputRef.current?.click()}
        aria-describedby={`${rulesId} ${keptId}`}
      >
        Choose files
      </Button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={MEDIA_ACCEPT}
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        data-testid="media-drop-input"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}
