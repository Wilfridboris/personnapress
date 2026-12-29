"use client";

import { useId, useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { joinNames, legName, type ItemUse, type TrayItem } from "@/lib/mediaTray";
import { platformName } from "@/lib/publishReadiness";
import { publicAlt } from "@/lib/videoCover";

const ALT_MAX = 500;

interface AltTextDialogProps {
  item: TrayItem | null;
  onClose: () => void;
  onSave: (alt: string) => void;
  isSaving: boolean;
  error: string | null;
}

/** "Edit alt text": one Field and Save (Story 34-19). */
export function AltTextDialog({ item, onClose, onSave, isSaving, error }: AltTextDialogProps) {
  const fieldId = useId();
  const [draft, setDraft] = useState("");
  const [openedFor, setOpenedFor] = useState<string | null>(null);
  // Load the item's current alt text each time the dialog opens for an item.
  if ((item?.key ?? null) !== openedFor) {
    setOpenedFor(item?.key ?? null);
    // The working name of a cover is not a description: ask for one instead.
    setDraft(publicAlt(item?.alt));
  }
  const tooLong = draft.length > ALT_MAX;

  return (
    <Dialog isOpen={item !== null} onClose={onClose} title="Edit alt text" size="sm" dismissible={!isSaving}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!tooLong && !isSaving) onSave(draft);
        }}
      >
        <Field
          id={fieldId}
          label="Alt text"
          hint="Describe what the image shows for people who cannot see it."
          counter={{ value: draft.length, max: ALT_MAX }}
          error={error}
          className="mb-6"
        >
          <Input value={draft} onChange={(e) => setDraft(e.target.value)} autoComplete="off" />
        </Field>
        <div data-modal-actions className="flex justify-end gap-3">
          <Button type="submit" variant="primary" loading={isSaving} loadingLabel="Saving" disabled={tooLong}>
            Save
          </Button>
          <Button type="button" variant="secondary" onClick={onClose} disabled={isSaving}>
            Cancel
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

interface RemoveDialogProps {
  item: TrayItem | null;
  uses: ItemUse[];
  onClose: () => void;
  onConfirm: () => void;
  isRemoving: boolean;
  error: string | null;
}

/**
 * "Remove this image?" A used item names the posts it leaves without media,
 * and the videos it is the cover of, in the danger tone; an unused one asks
 * plainly.
 */
export function RemoveMediaDialog({ item, uses, onClose, onConfirm, isRemoving, error }: RemoveDialogProps) {
  const noun = item?.kind === "video" ? "video" : "image";
  const used = uses.length > 0;
  const inPosts = uses.filter((u) => !u.cover);
  const covers = uses.filter((u) => u.cover);
  const consequences = [
    ...(inPosts.length > 0
      ? [`It is used by ${joinNames(inPosts.map((u) => u.name))}. Those posts will need new media.`]
      : []),
    ...(covers.length > 0
      ? [
          `It is the cover of your ${joinNames(covers.map((u) => legName(u.platform, u.postFormat)))}. ${
            covers.length === 1 ? `${platformName(covers[0].platform)} will pick the` : "Each platform will pick its own"
          } cover instead.`,
        ]
      : []),
  ];
  return (
    <ConfirmDialog
      isOpen={item !== null}
      onClose={onClose}
      onConfirm={onConfirm}
      title={`Remove this ${noun}?`}
      consequences={used ? consequences : undefined}
      confirmLabel={`Remove ${noun}`}
      tone={used ? "danger" : "default"}
      isLoading={isRemoving}
      loadingLabel="Removing"
      error={error}
    />
  );
}
