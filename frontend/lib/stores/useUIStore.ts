import { create } from "zustand";

type ModalType = string | null;

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastOptions {
  /** A button in the toast (Undo); clicking it also dismisses the toast. */
  action?: ToastAction;
  /** Milliseconds before the toast closes on its own (default 5000). */
  duration?: number;
}

export interface Toast extends ToastOptions {
  id: string;
  message: string;
  type: "success" | "error" | "info";
}

export const DEFAULT_TOAST_DURATION = 5000;

interface UIStore {
  isModalOpen: boolean;
  modalType: ModalType;
  openModal: (type: string) => void;
  closeModal: () => void;

  toasts: Toast[];
  /** Shows a toast and returns its id. */
  addToast: (message: string, type?: Toast["type"], options?: ToastOptions) => string;
  removeToast: (id: string) => void;

  isMobileDrawerOpen: boolean;
  openMobileDrawer: () => void;
  closeMobileDrawer: () => void;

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
    set((state) => ({
      toasts: [...state.toasts, { id, message, type, ...options }],
    }));
    return id;
  },
  removeToast: (id) =>
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    })),

  isMobileDrawerOpen: false,
  openMobileDrawer: () => set({ isMobileDrawerOpen: true }),
  closeMobileDrawer: () => set({ isMobileDrawerOpen: false }),

  upgradePromptMessage: null,
  showUpgradePrompt: (message) => set({ upgradePromptMessage: message }),
  hideUpgradePrompt: () => set({ upgradePromptMessage: null }),
}));

/** Close a toast from outside a component (for example after an Undo). */
export function removeToast(id: string): void {
  useUIStore.getState().removeToast(id);
}
