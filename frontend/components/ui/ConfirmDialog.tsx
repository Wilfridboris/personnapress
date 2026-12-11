"use client";

import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { Dialog, type DialogSize } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";

export type ConfirmDialogTone = "default" | "danger";

export interface ConfirmDialogProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  /** One or two sentences of context, in graphite. */
  description?: ReactNode;
  /** Exactly what is removed or changed, one item per line. */
  consequences?: string[];
  /** Appends "This cannot be undone." as the last described line. */
  irreversible?: boolean;
  /** Verb plus object: "Revoke token", never "Yes" or "OK". */
  confirmLabel: string;
  /** The button that closes without acting, such as "Keep editing". Defaults to "Cancel". */
  cancelLabel?: string;
  /** `danger` uses the danger button and focuses Cancel first. */
  tone?: ConfirmDialogTone;
  /** Legacy: `primary` maps to `default`, `danger` to `danger`. `tone` wins. */
  confirmVariant?: "primary" | "danger";
  /** The confirm button stays disabled until this exact value is typed. */
  typeToConfirm?: string;
  isLoading?: boolean;
  /** Confirm button text while `isLoading`. Defaults to `confirmLabel`. */
  loadingLabel?: string;
  triggerRef?: RefObject<HTMLElement | null>;
  error?: string | null;
  /** Extra content between the described block and the actions, such as confirmation fields. */
  children?: ReactNode;
  /** Keeps the confirm button disabled, for example until a field is valid. */
  confirmDisabled?: boolean;
  /** Element focused when the dialog opens; overrides the tone default. */
  initialFocusRef?: RefObject<HTMLElement | null>;
  size?: DialogSize;
}

export function ConfirmDialog({
  isOpen,
  onClose,
  onConfirm,
  title,
  description,
  consequences,
  irreversible = false,
  confirmLabel,
  cancelLabel = "Cancel",
  tone,
  confirmVariant,
  typeToConfirm,
  isLoading = false,
  loadingLabel,
  triggerRef,
  error,
  children,
  confirmDisabled = false,
  initialFocusRef,
  size,
}: ConfirmDialogProps) {
  const uid = useId();
  const titleId = `confirm-title-${uid}`;
  const descId = `confirm-desc-${uid}`;
  const typeInputId = `confirm-type-${uid}`;
  const confirmBtnRef = useRef<HTMLButtonElement>(null);
  const cancelBtnRef = useRef<HTMLButtonElement>(null);
  const typeInputRef = useRef<HTMLInputElement>(null);

  // Reset the typed value each time the dialog opens.
  const [typed, setTyped] = useState("");
  const [wasOpen, setWasOpen] = useState(isOpen);
  if (wasOpen !== isOpen) {
    setWasOpen(isOpen);
    if (isOpen) setTyped("");
  }

  const resolvedTone: ConfirmDialogTone = tone ?? (confirmVariant === "danger" ? "danger" : "default");
  const isDanger = resolvedTone === "danger";
  const expected = typeof typeToConfirm === "string" ? typeToConfirm.trim() : "";
  const needsTyping = expected.length > 0;
  const typedMismatch = needsTyping && typed.trim() !== expected;

  const hasDescription =
    description != null && description !== false && !(typeof description === "string" && description.trim() === "");
  const hasConsequences = !!consequences && consequences.length > 0;
  const hasDescribedBlock = hasDescription || hasConsequences || irreversible;

  const defaultFocusRef = isDanger ? cancelBtnRef : needsTyping ? typeInputRef : confirmBtnRef;

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title={title}
      titleId={titleId}
      descriptionId={hasDescribedBlock ? descId : undefined}
      triggerRef={triggerRef}
      initialFocusRef={initialFocusRef ?? defaultFocusRef}
      size={size}
      dismissible={!isLoading}
    >
      {hasDescribedBlock && (
        <div id={descId} className="mb-6 space-y-3 text-sm">
          {hasDescription && <p className="text-graphite">{description}</p>}
          {hasConsequences && (
            <ul className="list-disc space-y-1 pl-5 text-ink">
              {consequences.map((item, index) => (
                // Index keys: the list is static per render and may repeat a line.
                <li key={index}>{item}</li>
              ))}
            </ul>
          )}
          {irreversible && <p className="text-ink">This cannot be undone.</p>}
        </div>
      )}
      {needsTyping && (
        <div className="mb-6">
          <label htmlFor={typeInputId} className="block text-sm font-medium text-ink mb-1">
            Type <strong className="font-semibold">&ldquo;{expected}&rdquo;</strong> to confirm
          </label>
          <input
            ref={typeInputRef}
            id={typeInputId}
            type="text"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            className="w-full border border-ink rounded-none bg-white px-3 py-2 text-sm text-ink"
          />
        </div>
      )}
      {children}
      {error && (
        <p role="alert" className="text-sm text-danger mb-4">
          {error}
        </p>
      )}
      <div data-modal-actions className="flex gap-3 justify-end">
        <Button
          ref={confirmBtnRef}
          variant={isDanger ? "danger" : "primary"}
          onClick={onConfirm}
          disabled={confirmDisabled || typedMismatch}
          loading={isLoading}
          loadingLabel={loadingLabel ?? confirmLabel}
        >
          {confirmLabel}
        </Button>
        <Button ref={cancelBtnRef} variant="secondary" onClick={onClose} disabled={isLoading}>
          {cancelLabel}
        </Button>
      </div>
    </Dialog>
  );
}
