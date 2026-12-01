/**
 * Export targets (Epic 31, Story 31.9).
 *
 * `local` renders in this browser (the media worker, `export-clip`) and is
 * implemented here. `cloud` renders on the server and is Story 31.13: until
 * then `cloudExportAvailability` reports it unavailable with a plain reason,
 * and every caller reads availability from that one function.
 *
 * The default comes from `decideClippingSupport` (D-1): Local when a hardware
 * encoder covers the quality; when Cloud would be preferred but is
 * unavailable, Local with a clear note and an offer of 720p. The user's last
 * choice is remembered in local storage (there is no server-side preference).
 */

import type { ClippingSupport } from "../capabilities";
import type { ClipQuality } from "../outputSpec";

export type ExportTargetId = "local" | "cloud";

export interface ExportTargetAvailability {
  available: boolean;
  /** Plain reason shown next to a disabled choice; null when available. */
  reason: string | null;
}

export interface ExportTarget {
  id: ExportTargetId;
  label: string;
  description: string;
}

export const EXPORT_TARGETS: readonly ExportTarget[] = [
  { id: "local", label: "On this computer", description: "Uses this computer to create the video. Keep this tab open." },
  { id: "cloud", label: "In the cloud", description: "Creates the video on our servers, so you can close this tab." },
];

export const CLOUD_UNAVAILABLE_REASON = "Cloud export is not available yet. Export on this computer instead.";

/** The one place that says whether cloud export can be used (Story 31.13 implements it). */
export function cloudExportAvailability(): ExportTargetAvailability {
  return { available: false, reason: CLOUD_UNAVAILABLE_REASON };
}

export function localExportAvailability(support: ClippingSupport | null): ExportTargetAvailability {
  if (!support || support.status === "full") return { available: true, reason: null };
  return { available: false, reason: support.message };
}

export function targetAvailability(
  id: ExportTargetId,
  support: ClippingSupport | null,
  cloud: ExportTargetAvailability = cloudExportAvailability(),
): ExportTargetAvailability {
  return id === "cloud" ? cloud : localExportAvailability(support);
}

export interface ExportChoice {
  /** Null when neither target can be used. */
  target: ExportTargetId | null;
  quality: ClipQuality;
  /** Plain note about the default (for example why Local was chosen over Cloud). */
  note: string | null;
}

export const SLOW_LOCAL_NOTE =
  "This computer has no hardware video encoder, so exporting here can take longer than the clip itself. Exporting at 720p is faster.";
export const NO_TARGET_NOTE = "This browser cannot export clips yet.";

export function defaultExportChoice(
  support: ClippingSupport | null,
  cloud: ExportTargetAvailability = cloudExportAvailability(),
): ExportChoice {
  if (!support) return { target: "local", quality: "1080p", note: null };
  if (support.status === "full") {
    if (support.preferredExport === "local") return { target: "local", quality: support.localQuality, note: null };
    if (cloud.available) return { target: "cloud", quality: "1080p", note: null };
    // Cloud would be preferred but is unavailable: fall back to Local and offer 720p.
    return { target: "local", quality: support.capabilities.videoEncode["720p"].supported ? "720p" : support.localQuality, note: SLOW_LOCAL_NOTE };
  }
  if (support.status === "local_export_unavailable") {
    if (cloud.available) return { target: "cloud", quality: "1080p", note: support.message };
    return { target: null, quality: "1080p", note: `${support.message} ${cloud.reason ?? NO_TARGET_NOTE}` };
  }
  return { target: null, quality: "1080p", note: support.message };
}

/** Qualities the local target can encode in this browser. */
export function localQualities(support: ClippingSupport | null): ClipQuality[] {
  if (!support || support.status !== "full") return ["1080p", "720p"];
  const enc = support.capabilities.videoEncode;
  const out: ClipQuality[] = [];
  if (enc["1080p"].supported) out.push("1080p");
  if (enc["720p"].supported) out.push("720p");
  return out.length ? out : ["720p"];
}

// ── Remembered preference ────────────────────────────────────────────────────

export const EXPORT_PREFERENCE_KEY = "personnapress.clipExport.preference";

export interface ExportPreference {
  target: ExportTargetId;
  quality: ClipQuality;
}

type StorageLike = Pick<Storage, "getItem" | "setItem">;

function defaultStorage(): StorageLike | null {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function readExportPreference(storage: StorageLike | null = defaultStorage()): ExportPreference | null {
  try {
    const raw = storage?.getItem(EXPORT_PREFERENCE_KEY);
    if (!raw) return null;
    const value = JSON.parse(raw) as Partial<ExportPreference>;
    const target = value.target === "local" || value.target === "cloud" ? value.target : null;
    const quality = value.quality === "1080p" || value.quality === "720p" ? value.quality : null;
    return target && quality ? { target, quality } : null;
  } catch {
    return null;
  }
}

export function writeExportPreference(pref: ExportPreference, storage: StorageLike | null = defaultStorage()): void {
  try {
    storage?.setItem(EXPORT_PREFERENCE_KEY, JSON.stringify(pref));
  } catch {
    // Private windows and blocked storage: the default is used next time.
  }
}

/** The starting choice: the remembered one when its target and quality can be used, else the default. */
export function initialExportChoice(
  support: ClippingSupport | null,
  saved: ExportPreference | null,
  cloud: ExportTargetAvailability = cloudExportAvailability(),
): ExportChoice {
  const fallback = defaultExportChoice(support, cloud);
  if (!saved) return fallback;
  if (!targetAvailability(saved.target, support, cloud).available) return fallback;
  const qualities = saved.target === "local" ? localQualities(support) : (["1080p", "720p"] as ClipQuality[]);
  if (!qualities.includes(saved.quality)) return fallback;
  return { target: saved.target, quality: saved.quality, note: saved.target === fallback.target ? fallback.note : null };
}
