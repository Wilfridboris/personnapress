"use client";

import type { RefObject } from "react";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";

/** Shown when starting a brand voice update fails without a server message. */
export const UPDATE_BRAND_VOICE_ERROR = "Could not start the brand voice update. Try again.";

interface UpdateBrandVoiceDialogProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  clientName: string;
  isLoading?: boolean;
  error?: string | null;
  triggerRef?: RefObject<HTMLElement | null>;
}

/**
 * One confirmation for "Update brand voice", used on the Client page and the
 * Brand voice page. The backend keeps the current profile until the new one
 * is ready, so nothing is removed when this is confirmed.
 */
export function UpdateBrandVoiceDialog({
  isOpen,
  onClose,
  onConfirm,
  clientName,
  isLoading = false,
  error,
  triggerRef,
}: UpdateBrandVoiceDialogProps) {
  return (
    <ConfirmDialog
      isOpen={isOpen}
      onClose={onClose}
      onConfirm={onConfirm}
      title="Update brand voice?"
      description={`Read ${clientName}'s website and uploaded files again and rebuild the brand voice.`}
      consequences={[
        "The current brand voice stays until the new one is ready.",
        "Uploaded files are kept.",
      ]}
      confirmLabel="Update brand voice"
      loadingLabel="Starting"
      tone="default"
      isLoading={isLoading}
      error={error}
      triggerRef={triggerRef}
    />
  );
}
