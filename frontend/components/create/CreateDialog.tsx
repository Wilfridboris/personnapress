"use client";

import { useEffect, useId, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { Dialog } from "@/components/ui/Dialog";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import { CreateChoices } from "./CreateChoices";

/**
 * The Create dialog (kit 5.1 and 5.2). Mounted once in AppShell and opened
 * through the UI store (`openCreateDialog`), so every Create button opens the
 * same dialog. Choosing a card closes it and follows the link, leaving focus
 * to the next page; Esc and the close button return focus to the opener.
 */
export function CreateDialog() {
  const isOpen = useUIStore((s) => s.isCreateDialogOpen);
  const close = useUIStore((s) => s.closeCreateDialog);
  const activeClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients);
  const clientName = clients.find((c) => c.id === activeClientId)?.name;
  const descriptionId = useId();
  const pathname = usePathname();

  // Closed by choosing a card: the next page places focus (its H1, or the
  // Clips open-recording control), so focus does not go back to Create.
  // Reset each time the dialog opens (state adjusted during render).
  const [chosen, setChosen] = useState(false);
  const [wasOpen, setWasOpen] = useState(isOpen);
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (isOpen) setChosen(false);
  }
  const choose = () => {
    setChosen(true);
    close();
  };

  // A page change (Back, a link outside the dialog) leaves nothing open.
  const lastPathname = useRef(pathname);
  useEffect(() => {
    if (lastPathname.current === pathname) return;
    lastPathname.current = pathname;
    close();
  }, [pathname, close]);

  return (
    <Dialog
      isOpen={isOpen}
      onClose={close}
      title="Create"
      size="md"
      descriptionId={clientName ? descriptionId : undefined}
      returnFocus={!chosen}
    >
      {clientName && (
        <p id={descriptionId} className="-mt-2 mb-5 text-sm text-graphite">
          For {clientName}
        </p>
      )}
      <CreateChoices onChoose={choose} />
    </Dialog>
  );
}
