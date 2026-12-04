"use client";

import { Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Tooltip } from "@/components/ui/Tooltip";
import { useUIStore } from "@/lib/stores/useUIStore";
import { MOBILE_NAV_TRIGGER_ID } from "./nav-items";
import { useSidebarExpanded } from "./useSidebarExpanded";

/**
 * Sidebar Create (kit section 3): a full-width primary button from lg, a 44px
 * square ink icon button with a tooltip while the sidebar is collapsed.
 */
export function SidebarCreateButton() {
  const openCreateDialog = useUIStore((s) => s.openCreateDialog);
  const expanded = useSidebarExpanded();
  const button = (
    <Button
      variant="primary"
      iconStart={Plus}
      aria-label="Create"
      aria-haspopup="dialog"
      onClick={openCreateDialog}
      className="max-lg:size-11 max-lg:min-h-11 max-lg:p-0 lg:w-full"
    >
      <span className="hidden lg:inline">Create</span>
    </Button>
  );
  return (
    <div className="shrink-0 flex justify-center px-1.5 py-3 lg:px-3">
      {expanded ? (
        button
      ) : (
        <Tooltip content="Create" side="right" announce={false} fixed wrapperClassName="flex">
          {button}
        </Tooltip>
      )}
    </div>
  );
}

/**
 * Drawer Create: closes the drawer first, then opens the dialog. Focus is
 * parked on the hamburger, so it goes back there when the dialog closes.
 */
export function DrawerCreateButton() {
  const openCreateDialog = useUIStore((s) => s.openCreateDialog);
  const closeMobileDrawer = useUIStore((s) => s.closeMobileDrawer);

  function handleClick() {
    closeMobileDrawer();
    document.getElementById(MOBILE_NAV_TRIGGER_ID)?.focus();
    openCreateDialog();
  }

  return (
    <div className="shrink-0 px-3 py-3">
      <Button variant="primary" iconStart={Plus} fullWidth aria-haspopup="dialog" onClick={handleClick}>
        Create
      </Button>
    </div>
  );
}
