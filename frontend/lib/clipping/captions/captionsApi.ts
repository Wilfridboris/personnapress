/**
 * Caption routes (Epic 31, Story 31.8).
 *
 * `PUT  /clients/{clientId}/recordings/{recordingId}/clips/{clipId}/captions`  save settings and corrections
 * `DELETE` same path                                                            clear them
 * Both return the updated `Clip`; a discarded clip is refused with 409, a
 * corrected word outside the clip with 422 `CAPTION_WORD_OUT_OF_RANGE`.
 */
import { fetchAPI } from "@/lib/api";
import type { Clip } from "../clipsApi";
import type { ClipCaptions } from "./model";

export interface CaptionsApi {
  setCaptions(clientId: string, recordingId: string, clipId: string, captions: ClipCaptions): Promise<Clip>;
  clearCaptions(clientId: string, recordingId: string, clipId: string): Promise<Clip>;
}

const captionsPath = (clientId: string, recordingId: string, clipId: string) =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}/clips/${encodeURIComponent(clipId)}/captions`;

export const captionsApi: CaptionsApi = {
  setCaptions: (clientId, recordingId, clipId, captions) =>
    fetchAPI(captionsPath(clientId, recordingId, clipId), { method: "PUT", body: JSON.stringify(captions) }),
  clearCaptions: (clientId, recordingId, clipId) =>
    fetchAPI(captionsPath(clientId, recordingId, clipId), { method: "DELETE" }),
};
