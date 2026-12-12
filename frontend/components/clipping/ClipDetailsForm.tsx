"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Save } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";

/** Mirrors `TITLE_MAX_CHARS` and `HOOK_MAX_CHARS` in `backend/app/services/clipping/suggestion_validation.py`. */
export const TITLE_MAX = 80;
export const HOOK_MAX = 160;

/** The reason shown next to an edit control of a discarded clip. */
export const DISCARDED_REASON = "Discarded clips cannot be edited.";

interface ClipDetailsFormProps {
  clip: Clip;
  onSave: (text: { title: string; hook: string }) => Promise<Clip>;
  disabled?: boolean;
  /** Why editing is off; defaults to the discarded-clip reason. */
  disabledReason?: string;
}

const FIELD =
  "mt-1 block w-full border-[1.5px] border-ink bg-white px-3 py-2 text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink disabled:opacity-50";

/** Title and hook of the selected clip (Story 31.5). The server cleans the text and its answer is shown. */
export function ClipDetailsForm({ clip, onSave, disabled = false, disabledReason }: ClipDetailsFormProps) {
  const titleId = useId();
  const hookId = useId();
  const [title, setTitle] = useState(clip.title);
  const [hook, setHook] = useState(clip.hook ?? "");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const savedKey = `${clip.id}:${clip.title}:${clip.hook ?? ""}`;
  const [seenKey, setSeenKey] = useState(savedKey);
  if (seenKey !== savedKey) {
    setSeenKey(savedKey);
    setTitle(clip.title);
    setHook(clip.hook ?? "");
    if (!seenKey.startsWith(`${clip.id}:`)) setMessage(null);
  }
  const clipIdRef = useRef(clip.id);
  useEffect(() => {
    clipIdRef.current = clip.id;
  }, [clip.id]);
  const changed = title !== clip.title || hook !== (clip.hook ?? "");
  const saveReason = disabled
    ? (disabledReason ?? DISCARDED_REASON)
    : !changed
      ? "Save is off until you change the title or hook."
      : title.trim() === ""
        ? "Add a title to save."
        : undefined;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!changed || saving || disabled || title.trim() === "") return;
    const savingFor = clip.id;
    setSaving(true);
    setMessage(null);
    try {
      const saved = await onSave({ title, hook });
      if (clipIdRef.current !== savingFor) return;
      // The server cleans the text (no emoji or dashes); show what it stored.
      setTitle(saved.title);
      setHook(saved.hook ?? "");
      setMessage("Title and hook saved.");
    } catch (e) {
      if (clipIdRef.current === savingFor) {
        setMessage(e instanceof APIError ? e.message : "The title and hook could not be saved. Try again.");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="grid gap-3">
      <div>
        <label htmlFor={titleId} className="text-sm font-medium text-ink">
          Title
        </label>
        <input
          id={titleId}
          value={title}
          maxLength={TITLE_MAX}
          disabled={disabled || saving}
          onChange={(e) => setTitle(e.target.value)}
          className={FIELD + " min-h-11"}
        />
      </div>
      <div>
        <label htmlFor={hookId} className="text-sm font-medium text-ink">
          Hook
        </label>
        <textarea
          id={hookId}
          value={hook}
          maxLength={HOOK_MAX}
          rows={2}
          disabled={disabled || saving}
          onChange={(e) => setHook(e.target.value)}
          className={FIELD}
        />
      </div>
      <div className="flex flex-wrap items-start gap-3">
        <Button
          type="submit"
          variant="secondary"
          iconStart={Save}
          loading={saving}
          loadingLabel="Saving"
          disabledReason={saveReason}
        >
          Save title and hook
        </Button>
        <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
          {message ?? ""}
        </p>
      </div>
    </form>
  );
}
