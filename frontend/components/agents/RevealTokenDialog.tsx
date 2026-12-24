"use client";

import { useRef, useState, type RefObject } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Dialog } from "@/components/ui/Dialog";
import { useLeaveGuard } from "@/hooks/useLeaveGuard";
import { TOKEN_SAFETY_LINE, UNCOPIED_CONSEQUENCES } from "@/lib/aiAgents";
import type { AiAppSnippet } from "@/lib/aiApps";

interface RevealTokenDialogProps {
  token: string;
  /** What the token goes into: an app's command or settings, or the header. */
  snippets: readonly AiAppSnippet[];
  /** The parent drops the token here. */
  onClose: (copied: boolean) => void;
  triggerRef: RefObject<HTMLElement | null>;
}

/** Shows a new token once. Closing or leaving before it was copied asks first. */
export function RevealTokenDialog({ token, snippets, onClose, triggerRef }: RevealTokenDialogProps) {
  const copyRef = useRef<HTMLButtonElement>(null);
  const [copied, setCopied] = useState(false);
  const [confirming, setConfirming] = useState(false);

  // Esc, the backdrop, the close button and Done all come here.
  function requestClose() {
    if (copied) onClose(true);
    else setConfirming(true);
  }

  useLeaveGuard(!copied, requestClose);

  return (
    <>
      <Dialog
        isOpen
        onClose={requestClose}
        title="Copy your token now"
        descriptionId="agent-token-once"
        initialFocusRef={copyRef}
        triggerRef={triggerRef}
        className="md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto"
      >
        <p id="agent-token-once" className="mb-6 font-body text-sm text-ink">
          This is the only time you will see it.
        </p>
        <div className="mb-6 space-y-6">
          <CodeBlock
            label="Access token"
            value={token}
            copyButtonRef={copyRef}
            onCopied={() => setCopied(true)}
          />
          {snippets.map((snippet) => {
            const value = snippet.build(token);
            return (
              <CodeBlock
                key={snippet.label}
                label={snippet.label}
                hint={snippet.hint}
                value={value}
                // The server URL alone does not save the token.
                onCopied={value.includes(token) ? () => setCopied(true) : undefined}
              />
            );
          })}
          <p className="font-body text-sm text-ink">{TOKEN_SAFETY_LINE}</p>
        </div>
        <div data-modal-actions className="flex justify-end">
          <Button onClick={requestClose}>Done</Button>
        </div>
      </Dialog>
      <ConfirmDialog
        isOpen={confirming}
        onClose={() => setConfirming(false)}
        onConfirm={() => onClose(false)}
        title="Close without copying the token?"
        consequences={UNCOPIED_CONSEQUENCES}
        confirmLabel="Close anyway"
        cancelLabel="Back to the token"
        tone="danger"
      />
    </>
  );
}
