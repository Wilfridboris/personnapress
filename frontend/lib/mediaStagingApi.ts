/**
 * "Post my media" routes (batch 10).
 *
 * Files are staged before a Campaign exists. Each staged file is described only
 * by a server-signed token (24 hours); keep the tokens in upload order and send
 * them to `plan` and `create`. Nothing about a staged file is stored in the
 * database: the tokens live only in the page, so a reload loses them. Files
 * left in staging are deleted by an hourly sweep once they are older than 25
 * hours (`remove` deletes one straight away).
 *
 * `POST   /clients/{id}/media-staging/images`                    multipart `file` -> StagedImage
 * `POST   /clients/{id}/media-staging/videos/uploads`            { filename, content_type, byte_size } -> StagedVideoUpload (201)
 * `POST   /clients/{id}/media-staging/videos/{stagedId}/confirm` { upload_token } -> StagedVideo
 * `DELETE /clients/{id}/media-staging`                           { token } -> 204 (ready or upload token, even expired)
 * `POST   /clients/{id}/media-campaigns/plan`                    { items } -> MediaPlanResponse
 * `POST   /clients/{id}/media-campaigns`                         MediaCampaignCreate -> MediaCampaignCreated
 *        (201 when new; 200 with the same body when a Campaign already holds any of
 *        these files, so a double click, a second tab or a retry after a lost
 *        response never makes a second Campaign)
 *
 * Errors arrive as `APIError` with the server's code, for example
 * STAGED_FILE_EXPIRED (410, "This file expired. Add it again."; read the exact
 * token strings that expired or are gone with `expiredTokens(err)`),
 * STAGED_FILE_FORBIDDEN (403), STAGED_VIDEO_NOT_READY (409), MEDIA_TOO_MANY,
 * MEDIA_DUPLICATE, FORMAT_DOES_NOT_FIT, NO_MEDIA_PLATFORM (422), the video
 * refusals of the Campaign video upload (VIDEO_TYPE_NOT_ALLOWED, VIDEO_TOO_LARGE,
 * ...), TRIAL_EXPIRED and CAMPAIGN_LIMIT_EXCEEDED.
 */
import { APIError, apiErrorFromBody, fetchAPI } from "@/lib/api";
import type {
  MediaCampaignCreate,
  MediaCampaignCreated,
  MediaPlanResponse,
  StagedImage,
  StagedVideo,
  StagedVideoUpload,
} from "@/lib/types";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const API_BASE = `${API_URL}/api/v1`;

/** Ten minutes: an image is at most a few MB, so a longer wait means a dead connection. */
export const IMAGE_UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;

const NETWORK_MESSAGE = "The upload stopped. Check your connection and try again.";
export const CANCELLED_CODE = "UPLOAD_CANCELLED";

/**
 * The token strings a 410 STAGED_FILE_EXPIRED names (expired, or the staged file
 * is gone). Empty for any other error.
 */
export function expiredTokens(err: unknown): string[] {
  if (!(err instanceof APIError) || err.code !== "STAGED_FILE_EXPIRED") return [];
  const tokens = err.detail?.tokens;
  return Array.isArray(tokens) ? tokens.filter((t): t is string => typeof t === "string") : [];
}

const clientPath = (clientId: string) => `/clients/${encodeURIComponent(clientId)}`;

export interface ImageUploadOptions {
  /** Bytes sent so far and the total, as the browser reports them. */
  onProgress?: (sent: number, total: number) => void;
  signal?: AbortSignal;
}

/** POST the image as multipart with upload progress (fetch has no upload progress). */
function xhrUploadImage(clientId: string, file: File, { onProgress, signal }: ImageUploadOptions): Promise<StagedImage> {
  return new Promise<StagedImage>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new APIError("Upload cancelled.", CANCELLED_CODE, 0));
      return;
    }
    const xhr = new XMLHttpRequest();
    const onAbort = () => xhr.abort();
    signal?.addEventListener("abort", onAbort, { once: true });
    const done = () => signal?.removeEventListener("abort", onAbort);

    xhr.open("POST", `${API_BASE}${clientPath(clientId)}/media-staging/images`);
    xhr.withCredentials = true;
    xhr.timeout = IMAGE_UPLOAD_TIMEOUT_MS;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded, event.total);
    };
    xhr.onload = () => {
      done();
      let data: Record<string, unknown> | undefined;
      try {
        data = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        data = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        resolve(data as unknown as StagedImage);
        return;
      }
      reject(apiErrorFromBody(data, xhr.status, "This image could not be uploaded. Try again."));
    };
    const fail = () => {
      done();
      reject(new APIError(NETWORK_MESSAGE, "NETWORK_ERROR", 0));
    };
    xhr.onerror = fail;
    xhr.ontimeout = fail;
    xhr.onabort = () => {
      done();
      reject(new APIError("Upload cancelled.", CANCELLED_CODE, 0));
    };

    const form = new FormData();
    form.append("file", file);
    // Do NOT set Content-Type; the browser adds the multipart boundary.
    xhr.send(form);
  });
}

export interface MediaStagingApi {
  /** Stage one image (JPEG, PNG or WEBP, image size limit as the Campaign image upload). */
  uploadImage(clientId: string, file: File, options?: ImageUploadOptions): Promise<StagedImage>;
  /**
   * Sign a resumable upload for one video. Upload with `uploadVideoResumable(file, res.upload, ...)`
   * from `@/lib/videoUpload`, then call `confirmVideo` with `res.staged_id` and `res.upload_token`.
   */
  startVideoUpload(clientId: string, file: Pick<File, "name" | "type" | "size">): Promise<StagedVideoUpload>;
  /** Check the stored video; resolves with the ready token (a refusal deletes the file). */
  confirmVideo(clientId: string, stagedId: string, uploadToken: string): Promise<StagedVideo>;
  /** Remove a staged file (a ready token or an unconfirmed upload token). Expired tokens are accepted. */
  remove(clientId: string, token: string): Promise<void>;
  /** Which connected platforms the batch fits, with the chosen format and plain reasons. */
  plan(clientId: string, items: string[]): Promise<MediaPlanResponse>;
  /**
   * Make the Campaign; its post text is written by a job (poll the Campaign or `job_id`).
   * Idempotent: repeating it with any of the same tokens returns the existing Campaign.
   */
  create(clientId: string, body: MediaCampaignCreate): Promise<MediaCampaignCreated>;
}

export const mediaStagingApi: MediaStagingApi = {
  uploadImage: (clientId, file, options = {}) => xhrUploadImage(clientId, file, options),
  startVideoUpload: (clientId, file) =>
    fetchAPI(`${clientPath(clientId)}/media-staging/videos/uploads`, {
      method: "POST",
      body: JSON.stringify({ filename: file.name, content_type: file.type, byte_size: file.size }),
    }),
  confirmVideo: (clientId, stagedId, uploadToken) =>
    fetchAPI(`${clientPath(clientId)}/media-staging/videos/${encodeURIComponent(stagedId)}/confirm`, {
      method: "POST",
      body: JSON.stringify({ upload_token: uploadToken }),
    }),
  remove: (clientId, token) =>
    fetchAPI<void>(`${clientPath(clientId)}/media-staging`, {
      method: "DELETE",
      body: JSON.stringify({ token }),
    }),
  plan: (clientId, items) =>
    fetchAPI(`${clientPath(clientId)}/media-campaigns/plan`, {
      method: "POST",
      body: JSON.stringify({ items }),
    }),
  create: (clientId, body) =>
    fetchAPI(`${clientPath(clientId)}/media-campaigns`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
