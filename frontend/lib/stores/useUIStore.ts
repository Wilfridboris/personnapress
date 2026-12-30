import { create } from "zustand";

type ModalType = string | null;

/**
 * A button or link in the toast ("Undo", "See plans"). Clicking it also
 * dismisses the toast. Give `onClick`, `href`, or both.
 */
export interface ToastAction {
  label: string;
  onClick?: () => void;
  /** Renders the action as a link to this address. Another website ("https://...") opens in a new tab and the toast stays. */
  href?: string;
  /** "undo": the action reverses what the toast reports; the toast stays 10 s. */
  kind?: "undo";
}

export interface ToastOptions {
  action?: ToastAction;
  /**
   * Milliseconds before the toast closes on its own; `null` keeps it until it
   * is dismissed. Defaults: errors stay, an undo toast 10 s, others 6 s.
   */
  duration?: number | null;
  /**
   * The posts it is about (`postToastKey`). A newer toast about the same post
   * replaces it, so an old error never stays next to the good news.
   */
  about?: string[];
}

/** The toasts that still say something true once `toast` shows. */
function withoutAnswered(toasts: Toast[], toast: Toast): Toast[] {
  const news = toast.about;
  if (!news?.length) return toasts;
  return toasts.flatMap((t) => {
    if (!t.about?.length) return [t];
    const rest = t.about.filter((key) => !news.includes(key));
    if (rest.length === 0) return [];
    // One of several posts is settled; an error about it settles nothing.
    return [toast.type === "error" ? t : { ...t, about: rest }];
  });
}

export interface Toast extends ToastOptions {
  id: string;
  message: string;
  type: "success" | "error" | "info";
}

/** Info and success toasts close after 6 s. */
export const DEFAULT_TOAST_DURATION = 6000;
/** A toast offering Undo stays 10 s, so there is time to use it. */
export const UNDO_TOAST_DURATION = 10_000;
/** At most this many toasts show at once; the oldest goes first. */
export const MAX_TOASTS = 3;

/**
 * How long a toast stays, in ms, or null when it stays until dismissed.
 * Hover and focus pause the countdown (see `components/ui/Toast.tsx`).
 */
export function toastDuration(toast: Pick<Toast, "type" | "action" | "duration">): number | null {
  if (toast.duration !== undefined) return toast.duration;
  if (toast.type === "error") return null;
  if (toast.action?.kind === "undo") return UNDO_TOAST_DURATION;
  return DEFAULT_TOAST_DURATION;
}

interface UIStore {
  isModalOpen: boolean;
  modalType: ModalType;
  openModal: (type: string) => void;
  closeModal: () => void;

  toasts: Toast[];
  /**
   * Shows a toast and returns its id. A toast with the same message and type
   * (and no action) replaces the one already shown, and only the newest
   * MAX_TOASTS stay, so repeated errors that wait to be dismissed never pile up.
   */
  addToast: (message: string, type?: Toast["type"], options?: ToastOptions) => string;
  removeToast: (id: string) => void;
  /**
   * These posts (`postToastKey`) have a new time, are on their way or are out:
   * a note that asks to do something about one of them goes. Errors and good
   * news about them stay.
   */
  settleToasts: (about: string[]) => void;

  isMobileDrawerOpen: boolean;
  openMobileDrawer: () => void;
  closeMobileDrawer: () => void;

  /** The Create dialog (kit 5.1), mounted once in AppShell. */
  isCreateDialogOpen: boolean;
  openCreateDialog: () => void;
  closeCreateDialog: () => void;

  upgradePromptMessage: string | null;
  showUpgradePrompt: (message: string) => void;
  hideUpgradePrompt: () => void;
}

export const useUIStore = create<UIStore>((set) => ({
  isModalOpen: false,
  modalType: null,
  openModal: (type) => set({ isModalOpen: true, modalType: type }),
  closeModal: () => set({ isModalOpen: false, modalType: null }),

  toasts: [],
  addToast: (message, type = "info", options = {}) => {
    const id = `${Date.now()}-${Math.random()}`;
    const toast: Toast = { id, message, type, ...options };
    set((state) => {
      // Toasts with an action keep their own callbacks (one Undo per removed
      // post), so only plain toasts are treated as duplicates.
      const kept = toast.action
        ? state.toasts
        : state.toasts.filter((t) => t.action || t.message !== message || t.type !== type);
      return { toasts: [...withoutAnswered(kept, toast), toast].slice(-MAX_TOASTS) };
    });
    return id;
  },
  removeToast: (id) =>
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    })),
  settleToasts: (about) =>
    set((state) => {
      const kept = state.toasts.filter((t) => t.type !== "info" || !t.about?.some((key) => about.includes(key)));
      return kept.length === state.toasts.length ? state : { toasts: kept };
    }),

  isMobileDrawerOpen: false,
  openMobileDrawer: () => set({ isMobileDrawerOpen: true }),
  closeMobileDrawer: () => set({ isMobileDrawerOpen: false }),

  isCreateDialogOpen: false,
  openCreateDialog: () => set({ isCreateDialogOpen: true }),
  closeCreateDialog: () => set({ isCreateDialogOpen: false }),

  upgradePromptMessage: null,
  showUpgradePrompt: (message) => set({ upgradePromptMessage: message }),
  hideUpgradePrompt: () => set({ upgradePromptMessage: null }),
}));

/** Close a toast from outside a component (for example after an Undo). */
export function removeToast(id: string): void {
  useUIStore.getState().removeToast(id);
}
