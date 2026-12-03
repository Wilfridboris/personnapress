"use client";

import { useId, useRef } from "react";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";

interface ConfirmModalProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  description: string;
  confirmLabel: string;
  confirmVariant?: "primary" | "danger";
  isLoading?: boolean;
  triggerRef?: React.RefObject<HTMLButtonElement | null>;
  error?: string | null;
  /** Extra content between the description and the actions, such as confirmation fields. */
  children?: React.ReactNode;
  /** Keeps the confirm button disabled, for example until a typed confirmation matches. */
  confirmDisabled?: boolean;
  /** Confirm button text while `isLoading`. */
  loadingLabel?: string;
  /** Element focused when the dialog opens; the confirm button by default. */
  initialFocusRef?: React.RefObject<HTMLElement | null>;
}

export function ConfirmModal({
  isOpen,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel,
  confirmVariant = "primary",
  isLoading = false,
  triggerRef,
  error,
  children,
  confirmDisabled = false,
  loadingLabel = "Please wait...",
  initialFocusRef,
}: ConfirmModalProps) {
  const uid = useId();
  const titleId = `confirm-title-${uid}`;
  const descId = `confirm-desc-${uid}`;
  const confirmBtnRef = useRef<HTMLButtonElement>(null);

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={title}
      titleId={titleId}
      descriptionId={descId}
      triggerRef={triggerRef}
      initialFocusRef={initialFocusRef ?? confirmBtnRef}
    >
      <p
        id={descId}
        className="text-sm text-graphite mb-6"
      >
        {description}
      </p>
      {children}
      {error && (
        <p role="alert" className="text-sm text-danger mb-4">
          {error}
        </p>
      )}
      <div data-modal-actions className="flex gap-3 justify-end">
        <Button
          ref={confirmBtnRef}
          variant={confirmVariant}
          onClick={onConfirm}
          disabled={isLoading || confirmDisabled}
          aria-busy={isLoading}
        >
          {isLoading ? loadingLabel : confirmLabel}
        </Button>
        <Button variant="secondary" onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
      </div>
    </Modal>
  );
}
