"use client";

import { useId, useRef } from "react";
import { Check, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { acceptedKinds, isSingleItem, pickInstruction, pickReason, type PickItem } from "@/lib/mediaPick";
import { VIDEO_KEPT_NOTICE, videoThumbState } from "@/lib/videoAssets";
import { cn } from "@/lib/utils";
import type { LocalUpload } from "@/lib/mediaTray";
import type { MediaLimits, PostFormat } from "@/lib/types";

export interface MediaPickerDialogProps {
  isOpen: boolean;
  onClose: () => void;
  platform: string;
  platformName: string;
  format: PostFormat;
  limits: MediaLimits | null | undefined;
  /** Every image and video in the Campaign's Media. */
  items: PickItem[];
  /** The choice being made, in order. */
  chosen: string[];
  onToggle: (id: string) => void;
  /** Uploads started from this card, until Media lists them. */
  uploads: LocalUpload[];
  /** File types the format takes, for "Upload new". */
  accept: string;
  onUpload: (files: File[]) => void;
  loading?: boolean;
  saving: boolean;
  error: string | null;
  onSave: () => void;
}

/**
 * Kit 6.3 "Choose from media": the Campaign's images and videos in a large
 * dialog. Items that cannot go in this post stay visible, disabled, with the
 * reason written under them (a video's reason is the backend's own fit
 * message). "Upload new" adds to Media and chooses the item once it is ready.
 */
export function MediaPickerDialog({
  isOpen,
  onClose,
  platform,
  platformName,
  format,
  limits,
  items,
  chosen,
  onToggle,
  uploads,
  accept,
  onUpload,
  loading = false,
  saving,
  error,
  onSave,
}: MediaPickerDialogProps) {
  const uid = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const single = isSingleItem(format, limits);
  const takesVideo = acceptedKinds(platform, format).includes("video");
  const formatName = FORMAT_LABELS[format] ?? format;
  const ctx = { platform, format, limits, selectedCount: chosen.length };
  // Items in the post that Media does not list (expired, deleted, or a
  // featured image outside the pool) still count, so they show here and can
  // be taken out.
  const listed = new Set(items.map((item) => item.id));
  const unlisted = loading ? [] : chosen.filter((id) => !listed.has(id));

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title={`Choose media for ${platformName} ${formatName}`}
      size="lg"
      dismissible={!saving}
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-graphite">{pickInstruction(platform, format, limits)}</p>
          <Button
            variant="secondary"
            size="sm"
            iconStart={Upload}
            onClick={() => inputRef.current?.click()}
            aria-describedby={takesVideo ? `${uid}-kept` : undefined}
          >
            Upload new
          </Button>
          <input
            ref={inputRef}
            type="file"
            multiple={!single}
            accept={accept}
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            data-testid="media-picker-upload-input"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) onUpload(single ? files.slice(0, 1) : files);
            }}
          />
        </div>

        {takesVideo ? (
          <p id={`${uid}-kept`} className="text-sm text-ink text-pretty">{VIDEO_KEPT_NOTICE}</p>
        ) : null}

        <p className="sr-only" role="status" aria-live="polite">
          {single ? (chosen.length ? "1 item chosen." : "Nothing chosen.") : `${chosen.length} chosen.`}
        </p>

        {uploads.length > 0 ? (
          <ul className="space-y-2" aria-label="Uploads">
            {uploads.map((upload, i) => (
              <li key={upload.key} className="flex items-center gap-3">
                <MediaThumb
                  kind={upload.kind}
                  src={upload.doneUrl}
                  alt={upload.file.name}
                  index={i + 1}
                  total={uploads.length}
                  labelled
                  size="sm"
                  state={upload.state}
                  progress={upload.progress}
                />
                <div className="min-w-0 text-sm">
                  <p className="break-all text-ink">{upload.file.name}</p>
                  <p className={cn("text-xs", upload.state === "failed" ? "text-danger" : "text-graphite")}>
                    {upload.state === "failed"
                      ? upload.error ?? "Upload failed."
                      : upload.doneId
                        ? "Uploaded. It is chosen once it is ready."
                        : upload.state === "processing"
                          ? "Processing"
                          : "Uploading"}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        ) : null}

        {unlisted.length > 0 ? (
          <div className="space-y-2">
            <p className="text-sm text-graphite">In the post, but no longer in Media. Take them out to choose others.</p>
            <ul className="space-y-2" aria-label="Not in Media">
              {unlisted.map((id) => {
                const position = chosen.indexOf(id) + 1;
                return (
                  <li key={id} className="flex items-center gap-3" data-unlisted-item={id}>
                    <MediaThumb kind="image" index={position} total={chosen.length} labelled size="sm" state="failed" />
                    <p className="min-w-0 flex-1 text-sm text-ink">
                      {single ? "The chosen item is no longer in Media." : `Item ${position} is no longer in Media.`}
                    </p>
                    <Button variant="quiet" size="sm" iconStart={X} onClick={() => onToggle(id)}>
                      Take out{" "}<span className="sr-only">{`item ${position}`}</span>
                    </Button>
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}

        {loading ? (
          <p role="status" className="text-sm text-graphite">Loading media.</p>
        ) : items.length === 0 ? (
          <p className="text-sm text-graphite">No media yet. Upload an image or a video.</p>
        ) : (
          <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-4" aria-label="Media">
            {items.map((item, i) => {
              const position = chosen.indexOf(item.id);
              const selected = position >= 0;
              const reason = pickReason(ctx, { kind: item.kind, video: item.video, selected });
              const reasonId = `${uid}-reason-${i}`;
              return (
                <li key={item.id} className="flex flex-col gap-1.5" data-pick-item={item.id}>
                  <button
                    type="button"
                    aria-pressed={selected}
                    aria-disabled={reason ? true : undefined}
                    aria-describedby={reason ? reasonId : undefined}
                    onClick={() => {
                      if (!reason) onToggle(item.id);
                    }}
                    className={cn(
                      "relative flex flex-col items-start gap-1.5 border-2 p-1.5 text-left transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                      selected ? "border-ink bg-highlighter" : "border-transparent hover:border-border",
                      reason && "cursor-not-allowed opacity-40 hover:border-transparent",
                    )}
                  >
                    <MediaThumb
                      kind={item.kind}
                      src={item.url}
                      alt={item.alt}
                      index={i + 1}
                      total={items.length}
                      labelled
                      size="lg"
                      state={item.video ? videoThumbState(item.video.status) : "ready"}
                      durationSeconds={item.durationSeconds}
                      className="max-w-full"
                    />
                    <span className="line-clamp-2 break-all text-xs text-ink">{item.name}</span>
                    {selected ? (
                      <span className="absolute right-2 top-2 inline-flex items-center gap-1 border border-ink bg-white px-1.5 py-0.5 text-xs font-medium text-ink">
                        <Check className="size-3" aria-hidden="true" />
                        {single ? "Chosen" : `${position + 1}`}
                        <span className="sr-only">{single ? "" : " in the post"}</span>
                      </span>
                    ) : null}
                  </button>
                  {reason ? (
                    <p id={reasonId} className="text-xs text-graphite">
                      {reason}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}

        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

        <div data-modal-actions className="flex flex-wrap justify-end gap-3 pt-2">
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={onSave} loading={saving} loadingLabel="Saving media">
            Save media
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
