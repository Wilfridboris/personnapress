/**
 * Reframe crop routes and UI helpers (Epic 31, Story 31.7).
 *
 * `PUT  /clients/{clientId}/recordings/{recordingId}/clips/{clipId}/crop`  save
 * `DELETE` same path                                                        clear
 * Both return the updated `Clip`; a discarded clip is refused with 409.
 */
import { fetchAPI } from "@/lib/api";
import type { Clip } from "../clipsApi";
import type { ClipAspect } from "../outputSpec";
import type { ClipCrop } from "./cropPath";
import type { AnalyzeReframeParams, AnalyzeReframeResult } from "./analyzeReframe";

export interface ReframeApi {
  setCrop(clientId: string, recordingId: string, clipId: string, crop: ClipCrop): Promise<Clip>;
  clearCrop(clientId: string, recordingId: string, clipId: string): Promise<Clip>;
}

const cropPath = (clientId: string, recordingId: string, clipId: string) =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}/clips/${encodeURIComponent(clipId)}/crop`;

export const reframeApi: ReframeApi = {
  setCrop: (clientId, recordingId, clipId, crop) =>
    fetchAPI(cropPath(clientId, recordingId, clipId), { method: "PUT", body: JSON.stringify(crop) }),
  clearCrop: (clientId, recordingId, clipId) =>
    fetchAPI(cropPath(clientId, recordingId, clipId), { method: "DELETE" }),
};

/** The slice of the media worker client reframe uses (the client itself loads only by dynamic import). */
export interface ReframeWorker {
  run(
    op: "analyze-reframe",
    params: AnalyzeReframeParams,
    options?: { signal?: AbortSignal; onProgress?: (fraction: number) => void },
  ): Promise<AnalyzeReframeResult>;
  terminate(): void;
}

export const ASPECT_LABELS: Record<ClipAspect, string> = {
  "9:16": "9:16 vertical",
  "1:1": "1:1 square",
  "16:9": "16:9 wide",
};

/** Bounded status line after an analysis or for a stored crop. */
export function reframeLine(crop: ClipCrop | null, people?: AnalyzeReframeResult["people"]): string {
  if (!crop) return "No crop saved. Export uses a centre crop at 9:16.";
  if (crop.fit === "none") return `This recording already fits ${crop.aspect}. Nothing is cropped.`;
  if (crop.fit === "pad") return `The whole frame is kept at ${crop.aspect}, with bars at the sides or top and bottom.`;
  if (crop.mode === "manual") return "Fixed position. Export uses the position you set.";
  switch (crop.analysis?.status) {
    case "faces": {
      const moves = Math.max(0, countMoves(crop));
      const base = moves === 0 ? "Following the speaker with a steady frame." : `Following the speaker. ${moves} camera ${moves === 1 ? "move" : "moves"}.`;
      return people === "multiple" ? `${base} More than one person is in shot; the crop follows the one on screen most.` : base;
    }
    case "no_faces":
      return "No face found. Using a centre crop.";
    case "detector_unavailable":
      return "Face detection could not load. Using a centre crop.";
    default:
      return "Centre crop. Analyse to follow the speaker.";
  }
}

function countMoves(crop: ClipCrop): number {
  let moves = 0;
  let moving = false;
  for (let i = 1; i < crop.path.length; i += 1) {
    const changes = crop.path[i][1] !== crop.path[i - 1][1];
    if (changes && !moving) moves += 1;
    moving = changes;
  }
  return moves;
}
