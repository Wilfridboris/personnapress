export type Format = 'master' | 'phone';

export type FormatSpec = {
  width: number;
  height: number;
  /**
   * Output px per CSS px at camera scale 1.0. Master: the 1440 CSS px capture
   * viewport fills the 1920 px frame. Phone: one CSS px is one output px, and
   * the camera's cover clamp keeps the still filling the 4:5 frame.
   */
  base: number;
};

export const FORMATS: Record<Format, FormatSpec> = {
  master: { width: 1920, height: 1080, base: 1920 / 1440 },
  phone: { width: 1080, height: 1350, base: 1 },
};
