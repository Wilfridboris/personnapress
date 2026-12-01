/**
 * Clip to Campaign routes (Epic 31, Story 31.10).
 *
 * `GET  .../clips/{clipId}/campaign`  the linked Campaign, or which platforms would get the video and which are skipped
 * `POST .../clips/{clipId}/campaign`  make a pending Campaign from the export; its post text is drafted by a job
 */
import { fetchAPI } from "@/lib/api";
import type { Clip } from "./clipsApi";

export interface ClipCampaignPlatform {
  platform: string;
  post_format: string;
  label: string;
}

export interface ClipCampaignSkipped {
  platform: string;
  label: string;
  reason: string;
}

export interface ClipCampaignPreview {
  campaign_id: string | null;
  can_create: boolean;
  refusal: { code: string; message: string } | null;
  platforms: ClipCampaignPlatform[];
  skipped: ClipCampaignSkipped[];
  /** The clip as stored now (merge it instead of a local copy). */
  clip?: Clip | null;
}

export interface ClipCampaignCreated {
  campaign_id: string;
  job_id: string;
  platforms: ClipCampaignPlatform[];
  skipped: ClipCampaignSkipped[];
  clip: Clip;
}

export interface ClipCampaignApi {
  preview(clientId: string, recordingId: string, clipId: string): Promise<ClipCampaignPreview>;
  create(clientId: string, recordingId: string, clipId: string): Promise<ClipCampaignCreated>;
}

const campaignPath = (clientId: string, recordingId: string, clipId: string) =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}/clips/${encodeURIComponent(clipId)}/campaign`;

export const clipCampaignApi: ClipCampaignApi = {
  preview: (c, r, clip) => fetchAPI(campaignPath(c, r, clip)),
  create: (c, r, clip) => fetchAPI(campaignPath(c, r, clip), { method: "POST" }),
};
