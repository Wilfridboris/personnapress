/**
 * Legacy name for `Dialog` (Kit 4.4). New code imports `Dialog` from
 * `@/components/ui/Dialog`; this alias stays until every caller has moved.
 */
export {
  Dialog as Modal,
  MODAL_MOBILE_PANEL_CLASSES,
  MODAL_CLOSE_BUTTON_CLASSES,
  getVisibleFocusable,
} from "./Dialog";
export type { DialogProps as ModalProps } from "./Dialog";
