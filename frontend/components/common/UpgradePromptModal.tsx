"use client";

import { useRef } from "react";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";

/** Raised by the store when the backend refuses an action for the plan. Mounted once in AppShell. */
export function UpgradePromptModal() {
  const message = useUIStore((s) => s.upgradePromptMessage);
  const hide = useUIStore((s) => s.hideUpgradePrompt);
  const seePlansRef = useRef<HTMLAnchorElement>(null);

  return (
    <Dialog
      isOpen={Boolean(message)}
      onClose={hide}
      title="Subscription required"
      size="sm"
      initialFocusRef={seePlansRef}
    >
      <p className="text-sm text-graphite mb-6">{message}</p>
      <div data-modal-actions className="flex gap-3 justify-end">
        <Button ref={seePlansRef} href={CHOOSE_PLAN_HREF} onClick={hide}>
          See plans
        </Button>
        <Button variant="secondary" onClick={hide}>
          Cancel
        </Button>
      </div>
    </Dialog>
  );
}
