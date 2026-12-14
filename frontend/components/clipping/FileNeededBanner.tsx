"use client";

import { useEffect, useId, useRef, useState } from "react";
import { FileVideo, FolderOpen } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useStickyBar } from "@/hooks/useStickyFooter";
import { cn } from "@/lib/utils";
import { fileHandleStore, type FileHandleStore } from "@/lib/clipping/fileHandles";

/** The banner's first line. */
export const FILE_NEEDED_TITLE = "This step needs the recording file.";

/** The same list as the other recording file inputs. */
const ACCEPT = "video/*,.mp4,.mov,.webm,.mkv,.m4v";

export interface FileNeededBannerProps {
  recordingId: string;
  /** The recording's file name from the server; shown until a remembered file names itself. */
  fileName?: string | null;
  /**
   * Receives the chosen or reopened file. The caller checks it (fingerprint)
   * and shows its own message; resolve `false` when it does not match, so the
   * file is not remembered (a reopened file that does not match is forgotten).
   */
  onFile: (file: File) => void | boolean | Promise<void | boolean>;
  /** The caller is checking the file (fingerprint): the actions wait. */
  checking?: boolean;
  /** One line under the actions, for example the shipped mismatch message. */
  error?: string | null;
  /** Why the file cannot be chosen yet (for example while the recording details load). */
  disabledReason?: string;
  /** Stick to the top of the scrolling page. Default true. */
  sticky?: boolean;
  /** Element id, so disabled reasons elsewhere can point here. */
  id?: string;
  className?: string;
  /** Tests inject a fake store. */
  store?: FileHandleStore;
}

type Note = { kind: "info" | "error"; text: string } | null;

/**
 * One banner for every step that needs the recording file (preview, reframe
 * analysis, export) while none is loaded (Story 34-42). Where the browser can
 * remember files, it offers "Reopen {name}" for the file chosen before; the
 * browser asks for permission on that click. Elsewhere it offers a plain file
 * picker. The file never leaves this computer.
 */
export function FileNeededBanner({
  recordingId,
  fileName = null,
  onFile,
  checking = false,
  error = null,
  disabledReason,
  sticky = true,
  id,
  className,
  store = fileHandleStore,
}: FileNeededBannerProps) {
  const headingId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  // While it sticks, the banner sets --sticky-top: the page's scroll padding
  // keeps a focused element clear of it (WCAG 2.4.11).
  const stickyRef = useStickyBar("top");
  const [remembered, setRemembered] = useState<{ recordingId: string; name: string } | null>(null);
  const [working, setWorking] = useState<"reopen" | "choose" | null>(null);
  const [note, setNote] = useState<Note>(null);
  // The handle picker said "unsupported" after an await: the next click uses the plain input.
  const [plainInput, setPlainInput] = useState(false);
  const recordingRef = useRef(recordingId);
  useEffect(() => {
    recordingRef.current = recordingId;
  }, [recordingId]);

  // The remembered file of this recording, if the browser can remember files.
  useEffect(() => {
    if (!store.canRemember()) return;
    let active = true;
    store
      .get(recordingId)
      .then((handle) => {
        if (active) setRemembered(handle ? { recordingId, name: handle.name } : null);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [recordingId, store]);

  const rememberedName = remembered?.recordingId === recordingId ? remembered.name : null;
  const busy = working !== null || checking;
  const blocked = typeof disabledReason === "string" && disabledReason.trim().length > 0;

  async function deliver(file: File): Promise<boolean> {
    const result = await onFile(file);
    return result !== false;
  }

  async function reopen() {
    if (busy || blocked) return;
    const forRecording = recordingId;
    setWorking("reopen");
    setNote(null);
    try {
      const result = await store.reopen(forRecording);
      if (recordingRef.current !== forRecording) return;
      if (result.status === "opened") {
        const matched = await deliver(result.file);
        if (!matched) {
          await store.forget(forRecording);
          if (recordingRef.current === forRecording) setRemembered(null);
        }
      } else if (result.status === "denied") {
        setNote({ kind: "info", text: "Reading the file was not allowed. Choose the file instead." });
      } else if (result.status === "gone") {
        setRemembered(null);
        setNote({ kind: "info", text: "The file could not be found where it was. Choose the file." });
      } else {
        // Nothing remembered any more (another user, or cleared): just ask for the file.
        setRemembered(null);
        setNote({ kind: "info", text: "Choose the file." });
      }
    } catch {
      setNote({ kind: "error", text: "The file could not be opened. Choose the file." });
    } finally {
      setWorking(null);
    }
  }

  async function choose() {
    if (busy || blocked) return;
    if (plainInput || !store.canRemember()) {
      // Synchronous, inside the click: the browser opens its file dialog.
      inputRef.current?.click();
      return;
    }
    const forRecording = recordingId;
    setWorking("choose");
    setNote(null);
    try {
      const result = await store.pick();
      if (result.status === "unsupported") {
        // After an await the click no longer counts as the user's: never open the input from here.
        setPlainInput(true);
        setNote({ kind: "info", text: "Choose the file again." });
        return;
      }
      if (result.status !== "picked" || recordingRef.current !== forRecording) return;
      const matched = await deliver(result.file);
      if (matched) {
        await store.remember(forRecording, result.handle);
        if (recordingRef.current === forRecording) setRemembered({ recordingId: forRecording, name: result.handle.name });
      }
    } catch {
      setNote({ kind: "error", text: "The file could not be opened. Choose it again." });
    } finally {
      setWorking(null);
    }
  }

  const message = error ?? (note?.kind === "error" ? note.text : null);
  const info = !error && note?.kind === "info" ? note.text : null;
  // One polite live region for progress and notes; errors use role="alert" below.
  const status = checking ? "Checking the file." : working === "reopen" ? "Opening the file." : (info ?? "");
  // Every button that waits says why (Button keeps it focusable with aria-disabled).
  const waitReason = checking
    ? "Wait while the file is checked."
    : working === "reopen"
      ? "Wait while the file opens."
      : working === "choose"
        ? "Wait for the file to be chosen."
        : undefined;

  return (
    <section
      ref={sticky ? stickyRef : undefined}
      id={id}
      aria-labelledby={headingId}
      data-file-needed=""
      data-sticky-bar={sticky ? "top" : undefined}
      className={cn(
        "z-20 border-[1.5px] border-ink bg-highlighter px-4 py-3 text-ink sm:px-5",
        // Below the fixed mobile top bar (56px below md, 0 from md), never under it.
        sticky && "sticky top-[var(--app-header-height)]",
        className,
      )}
    >
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <FileVideo className="mt-0.5 size-5 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <p id={headingId} className="text-sm font-semibold text-pretty">
              {FILE_NEEDED_TITLE}
            </p>
            <p className="text-sm text-pretty [overflow-wrap:anywhere]">
              {fileName ? `The file is ${fileName}. ` : ""}It stays on this computer.
            </p>
          </div>
        </div>
        <div className="flex min-w-0 flex-wrap items-start gap-2">
          {rememberedName ? (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                iconStart={FolderOpen}
                loading={working === "reopen" || (checking && working === null)}
                loadingLabel={working === "reopen" ? "Opening" : "Checking"}
                disabledReason={disabledReason ?? (working === "reopen" ? undefined : waitReason)}
                onClick={() => void reopen()}
                className="max-w-full bg-paper text-left"
              >
                <span className="[overflow-wrap:anywhere]">Reopen {rememberedName}</span>
              </Button>
              {!blocked && (
                <Button
                  type="button"
                  variant="quiet"
                  size="sm"
                  disabledReason={waitReason}
                  onClick={() => void choose()}
                >
                  Choose another file
                </Button>
              )}
            </>
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              iconStart={FileVideo}
              loading={working === "choose" || checking}
              disabledReason={disabledReason ?? (working === "choose" ? undefined : waitReason)}
              onClick={() => void choose()}
              className="bg-paper"
            >
              Choose the file
            </Button>
          )}
        </div>
      </div>
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPT}
        tabIndex={-1}
        aria-hidden="true"
        className="sr-only"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) void deliver(f);
        }}
      />
      <p role="status" aria-live="polite" className="mt-1 text-sm text-pretty">
        {status}
      </p>
      {message && (
        <p role="alert" className="mt-2 text-sm font-medium text-pretty">
          {message}
        </p>
      )}
    </section>
  );
}
