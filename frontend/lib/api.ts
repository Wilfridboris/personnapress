import type { AgentTokenCreatePayload, AgentTokenCreateResponse, AgentTokenListResponse, Article, ArticleListResponse, ExpandedBrandVoiceProfile, CampaignCreate, CampaignListResponse, CampaignPostFormatState, ClientListResponse, ClientResponse, Campaign, ConnectedAppListResponse, ConnectionCreatePayload, DashboardStats, DashboardSummary, DeliveryToken, DeliveryTokenCreateResponse, DeliveryTokenListResponse, DeliveryTokenScope, FileListResponse, GitHubDetectionResult, Job, MediaItem, MediaSelectionItem, VideoAsset, VideoAssetListResponse, VideoUploadResponse, YouTubeDisconnected, LinkedInOrg, LinkedInTargetPayload, PlatformConnectionStatus, PlatformConnectionsResponse, PollContent, PostFormat, PublishHeadlessResponse, QuestionnairePayload, RevisionDetail, RevisionListResponse, RoadmapApproveResponse, RoadmapConfig, RoadmapCreateResponse, RoadmapListResponse, RoadmapStatusResponse, ScheduleRun, ShortVisibility, SubscriptionInfo, TextVersion, ThreadContent, TrialReelChoice } from "./types";
import { API_ORIGIN } from "./apiOrigin";

const API_BASE = `${API_ORIGIN}/api/v1`;

export class APIError extends Error {
  readonly code: string;
  readonly status: number;
  /** The server's `error.detail` object when it sent one (for example limit refusals). */
  readonly detail: Record<string, unknown> | undefined;
  constructor(message: string, code: string, status = 0, detail?: Record<string, unknown>) {
    super(message);
    this.name = "APIError";
    this.code = code;
    this.status = status;
    this.detail = detail;
  }
}

/**
 * Build the APIError for a non-OK response body.
 *
 * FastAPI HTTPException wraps detail as: {"detail": {"error": {"code": "...", "message": "..."}}}
 * Custom handlers (rate limiter) send: {"error": {"code": "...", "message": "..."}}
 * Both shapes are supported.
 */
export function apiErrorFromBody(
  data: Record<string, unknown> | undefined,
  status: number,
  fallbackMessage = "Something went wrong.",
): APIError {
  const detail = data?.detail as Record<string, unknown> | string | undefined;
  const nestedError =
    typeof detail === "object" && detail !== null
      ? (detail as Record<string, unknown>).error
      : undefined;
  const errShape = (nestedError ?? data?.error) as
    | { message?: string; code?: string; detail?: unknown; violations?: unknown }
    | undefined;
  const message =
    errShape?.message ??
    (typeof detail === "string" ? detail : undefined) ??
    fallbackMessage;
  const code = errShape?.code ?? "UNKNOWN_ERROR";
  // FastAPI request validation (422) sends `detail` as a list of field errors;
  // expose it as `detail.errors` so callers can map each field.
  const extra =
    errShape?.detail && typeof errShape.detail === "object" && !Array.isArray(errShape.detail)
      ? (errShape.detail as Record<string, unknown>)
      : Array.isArray(detail)
        ? { errors: detail as unknown[] }
        : // FORMAT_VALIDATION_FAILED: what is wrong with each post.
          Array.isArray(errShape?.violations)
          ? { violations: errShape.violations as unknown[] }
          : undefined;
  return new APIError(message, code, status, extra);
}

export async function fetchAPI<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });

  if (res.status === 204) {
    return undefined as T;
  }

  let data: Record<string, unknown>;
  try {
    data = (await res.json()) as Record<string, unknown>;
  } catch {
    throw new APIError(`Request failed (${res.status})`, "NETWORK_ERROR");
  }

  if (!res.ok) {
    throw apiErrorFromBody(data, res.status);
  }

  return data as T;
}

async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  return fetchAPI<T>(path, options);
}

export const clientsApi = {
  list: () => apiFetch<ClientListResponse>("/clients"),
  get: (id: string) => apiFetch<ClientResponse>(`/clients/${id}`),
  create: (data: { name: string; website_url?: string }) =>
    apiFetch<ClientResponse>("/clients", { method: "POST", body: JSON.stringify(data) }),
  patch: (
    id: string,
    data: {
      name?: string;
      website_url?: string;
      confirm_url_change?: boolean;
      brand_voice_profile?: ExpandedBrandVoiceProfile | null;
    },
  ) =>
    apiFetch<ClientResponse | { requires_confirmation: boolean; domain: string }>(
      `/clients/${id}`,
      { method: "PATCH", body: JSON.stringify(data) }
    ),
  delete: (id: string) => apiFetch<void>(`/clients/${id}`, { method: "DELETE" }),
  ingest: (id: string) =>
    apiFetch<{ job_id: string }>(`/clients/${id}/ingest`, { method: "POST" }),
  submitQuestionnaire: (id: string, data: QuestionnairePayload) =>
    apiFetch<{ job_id: string }>(`/clients/${id}/questionnaire`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  deleteSample: (id: string, index: number, text?: string) =>
    apiFetch<void>(`/clients/${id}/voice-samples/${index}`, {
      method: "DELETE",
      ...(text !== undefined ? { body: JSON.stringify({ text }) } : {}),
    }),
  voicePreview: (id: string) =>
    apiFetch<{ preview: string }>(`/clients/${id}/voice-preview`, { method: "POST" }),
};

export const jobsApi = {
  get: (id: string) => apiFetch<Job>(`/jobs/${id}`),
};

export const filesApi = {
  list: (clientId: string) =>
    apiFetch<FileListResponse>(`/clients/${clientId}/files`),
  delete: (clientId: string, filename: string) =>
    apiFetch<void>(`/clients/${clientId}/files/${encodeURIComponent(filename)}`, {
      method: "DELETE",
    }),
};

/** Sent only when the Blog stays out: the server's default is that it goes along. */
const withBlogField = (options?: { withBlog?: boolean }) =>
  options?.withBlog === false ? { with_blog: false } : {};

/** Posts to schedule at one time; the time carries its zone. */
export interface ScheduleRunInput {
  scheduled_at: string;
  platforms: string[];
}

export const campaignsApi = {
  /**
   * GET /campaigns (s25). Filters combine with AND; a comma list ORs within itself.
   * `status`: display keys needs_review, approved, scheduled, published,
   * partially_published, failed, rejected, writing (stored statuses still work).
   * `from` (inclusive) and `to` (exclusive) are ISO times: Campaigns with a post
   * published or scheduled in that range. `per_page` is capped at 100.
   */
  listPaginated: (params: {
    client_id?: string;
    status?: string;
    page?: number;
    per_page?: number;
    platform?: string;
    post_format?: string;
    source?: string;
    q?: string;
    from?: string;
    to?: string;
  }) => {
    const query = new URLSearchParams();
    if (params.client_id) query.set("client_id", params.client_id);
    if (params.status) query.set("status", params.status);
    if (params.page != null) query.set("page", String(params.page));
    if (params.per_page != null) query.set("per_page", String(params.per_page));
    if (params.platform) query.set("platform", params.platform);
    if (params.post_format) query.set("post_format", params.post_format);
    if (params.source) query.set("source", params.source);
    if (params.q && params.q.trim()) query.set("q", params.q.trim());
    if (params.from) query.set("from", params.from);
    if (params.to) query.set("to", params.to);
    const qs = query.toString();
    return apiFetch<CampaignListResponse>(`/campaigns${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => apiFetch<Campaign>(`/campaigns/${id}`),
  create: (data: CampaignCreate) =>
    apiFetch<{ job_id: string; campaign_id: string }>("/campaigns", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  approve: (id: string) =>
    apiFetch<{
      id: string;
      status: string;
      client_id: string;
      /** The posts that did not go out: their time passed before this approval. */
      dropped_platforms?: string[];
    }>(`/campaigns/${id}/approve`, { method: "POST" }),
  reject: (id: string, reason?: string) =>
    apiFetch<{ id: string; status: string; rejection_reason: string | null }>(`/campaigns/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason: reason ?? null }),
    }),
  /** Undo a reject: the post goes back to pending approval (Plan My Week). */
  restore: (id: string) =>
    apiFetch<{ id: string; status: string }>(`/campaigns/${id}/restore`, { method: "POST" }),
  regenerate: (id: string) =>
    apiFetch<{ campaign_id: string; job_id: string }>(`/campaigns/${id}/regenerate`, { method: "POST" }),
  /** Draft (again) the post text of a Campaign made from a clip (Story 31.10); joins a running draft. */
  retryClipCopy: (id: string) =>
    apiFetch<{ campaign_id: string; job_id: string }>(`/campaigns/${id}/clip-copy`, { method: "POST" }),
  /** `withBlog: false`: the Blog does not go live with these posts (it does when left out). */
  publishNow: (id: string, platforms?: string[], options?: { withBlog?: boolean }) => {
    const body = { ...(platforms !== undefined ? { platforms } : {}), ...withBlogField(options) };
    return apiFetch<{ job_id: string }>(`/campaigns/${id}/publish`, {
      method: "POST",
      ...(Object.keys(body).length > 0 ? { body: JSON.stringify(body) } : {}),
    });
  },
  regenerateImage: (id: string) =>
    apiFetch<{ image_url: string; image_alt: string; image_regen_count: number }>(
      `/campaigns/${id}/image/regenerate`,
      { method: "POST" }
    ),
  patch: (id: string, data: { blog_html?: string; blog_title?: string; x_post?: string; linkedin_post?: string; instagram_caption?: string; facebook_post?: string; threads_post?: string }) =>
    apiFetch<Campaign>(`/campaigns/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  /** `withBlog: false`: the Blog does not go live with these posts (it does when left out). */
  schedule: (id: string, scheduledAt: string, platforms?: string[], options?: { withBlog?: boolean }) =>
    apiFetch<{ job_id: string; scheduled_at: string }>(`/campaigns/${id}/publish/schedule`, {
      method: "POST",
      body: JSON.stringify({
        scheduled_at: scheduledAt,
        ...(platforms !== undefined ? { platforms } : {}),
        ...withBlogField(options),
      }),
    }),
  /**
   * Several times, each with its platforms. `replace` takes the place of every
   * time that still waits; without it nothing may be scheduled yet.
   */
  scheduleRuns: (id: string, runs: ScheduleRunInput[], options?: { withBlog?: boolean; replace?: boolean }) =>
    apiFetch<{ job_id: string; scheduled_at: string; runs?: (ScheduleRun & { job_id: string })[] }>(
      `/campaigns/${id}/publish/schedule`,
      {
        method: options?.replace ? "PUT" : "POST",
        body: JSON.stringify({
          runs,
          // Said out loud: a change that does not say it keeps what was chosen before.
          ...(options?.withBlog !== undefined ? { with_blog: options.withBlog } : {}),
        }),
      },
    ),
  cancelSchedule: (id: string) =>
    // `publishing`: one run had started already and goes on.
    apiFetch<{ campaign_id: string; status: string; publishing?: boolean; published_platforms?: string[] }>(`/campaigns/${id}/publish/schedule`, {
      method: "DELETE",
    }),
  reschedule: (id: string, scheduledAt: string, platforms?: string[]) =>
    // job_id is null when only the Blog was waiting.
    apiFetch<{ job_id: string | null; scheduled_at: string }>(`/campaigns/${id}/publish/schedule`, {
      method: "PUT",
      body: JSON.stringify({ scheduled_at: scheduledAt, ...(platforms !== undefined ? { platforms } : {}) }),
    }),
  // postAgainAnyway confirms a retry after an unknown outcome: the backend
  // then clears its "post may already be live" marker for this platform.
  retryPublish: (id: string, platform: string, options?: { postAgainAnyway?: boolean }) =>
    apiFetch<{ job_id: string }>(`/campaigns/${id}/publish/retry`, {
      method: "POST",
      body: JSON.stringify(
        options?.postAgainAnyway ? { platform, post_again_anyway: true } : { platform },
      ),
    }),
  // The person found the post on the platform: nothing is sent, its unknown result becomes a success.
  confirmLive: (id: string, platform: string) =>
    apiFetch<{ platform: string; result: string; campaign_status: Campaign["status"] }>(
      `/campaigns/${id}/publish/confirm-live`,
      { method: "POST", body: JSON.stringify({ platform }) },
    ),
  publishHeadless: (id: string, scheduledAt?: string) =>
    apiFetch<PublishHeadlessResponse>(`/campaigns/${id}/publish-headless`, {
      method: "POST",
      ...(scheduledAt !== undefined ? { body: JSON.stringify({ scheduled_at: scheduledAt }) } : {}),
    }),
  patchImage: (id: string, body: { image_url?: string; image_alt?: string }) =>
    apiFetch<{ image_url: string | null; image_alt: string | null }>(`/campaigns/${id}/image`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  getPostFormats: (id: string) =>
    apiFetch<{ posts: CampaignPostFormatState[] }>(`/campaigns/${id}/post-formats`),
  setPostFormat: (id: string, platform: string, post_format: PostFormat) =>
    apiFetch<CampaignPostFormatState>(
      `/campaigns/${id}/post-formats/${encodeURIComponent(platform)}`,
      { method: "PATCH", body: JSON.stringify({ post_format }) }
    ),
  /** Create the LinkedIn Document PDF again (Story 28.9); redraft also redrafts the slides. */
  regenerateDocument: (id: string, platform: string, redraft = false) =>
    apiFetch<CampaignPostFormatState>(
      `/campaigns/${id}/post-formats/${encodeURIComponent(platform)}/document/regenerate`,
      { method: "POST", body: JSON.stringify({ redraft }) }
    ),
  /** Add a connected platform to the Campaign, or remove it (s20). */
  setPostInclusion: (id: string, platform: string, included: boolean) =>
    apiFetch<CampaignPostFormatState>(
      `/campaigns/${id}/post-formats/${encodeURIComponent(platform)}/inclusion`,
      { method: "PUT", body: JSON.stringify({ included }) }
    ),
  /** Save Thread or Poll content the user wrote (s20 endpoint, used by s21). */
  setPostContent: (id: string, platform: string, content: ThreadContent | PollContent) =>
    apiFetch<CampaignPostFormatState>(
      `/campaigns/${id}/post-formats/${encodeURIComponent(platform)}/content`,
      { method: "PUT", body: JSON.stringify({ content }) }
    ),
};

/** Campaign media pool and per-post ordered media selection (Story 28.2). */
export const campaignMediaApi = {
  list: (campaignId: string) =>
    apiFetch<{ items: MediaItem[] }>(`/campaigns/${campaignId}/media-items`),
  upload: async (campaignId: string, file: File, alt?: string): Promise<MediaItem> => {
    const form = new FormData();
    form.append("file", file);
    if (alt) form.append("alt", alt);
    // Do NOT set Content-Type; the browser adds the multipart boundary.
    let res: Response;
    try {
      res = await fetch(`${API_BASE}/campaigns/${campaignId}/media-items`, {
        method: "POST",
        credentials: "include",
        body: form,
      });
    } catch {
      throw new APIError("Image upload failed. Check your connection and try again.", "NETWORK_ERROR", 0);
    }
    let data: Record<string, unknown>;
    try {
      data = (await res.json()) as Record<string, unknown>;
    } catch {
      throw new APIError(`Upload failed (${res.status})`, "NETWORK_ERROR", res.status);
    }
    if (!res.ok) {
      throw apiErrorFromBody(data, res.status, "Upload failed.");
    }
    return data as unknown as MediaItem;
  },
  /** Set one pool image's alt text (Story 34-19); blank clears it. */
  patchAlt: (campaignId: string, mediaItemId: string, alt: string) =>
    apiFetch<MediaItem>(`/campaigns/${campaignId}/media-items/${encodeURIComponent(mediaItemId)}`, {
      method: "PATCH",
      body: JSON.stringify({ alt }),
    }),
  remove: (campaignId: string, mediaItemId: string) =>
    apiFetch<void>(`/campaigns/${campaignId}/media-items/${encodeURIComponent(mediaItemId)}`, {
      method: "DELETE",
    }),
  setSelection: <P extends string>(
    campaignId: string,
    platform: P,
    body: {
      caption?: string;
      share_to_feed?: boolean;
      /** Story 36-8: a field left out keeps its value, null clears it. */
      cover_media_id?: string | null;
      cover_offset_ms?: number | null;
      trial?: TrialReelChoice | null;
      /** Story 32-5, a YouTube Short: `caption` is its description. Null for `made_for_kids` takes the channel's answer. */
      title?: string;
      visibility?: ShortVisibility;
      made_for_kids?: boolean | null;
      altered_content?: boolean;
      // Without items a YouTube Short keeps its video (Story 32-6); every other post would lose its media.
    } & (P extends "youtube" ? { items?: MediaSelectionItem[] } : { items: MediaSelectionItem[] }),
    options: { signal?: AbortSignal } = {},
  ) =>
    apiFetch<CampaignPostFormatState>(
      `/campaigns/${campaignId}/post-formats/${encodeURIComponent(platform)}/media`,
      { method: "PUT", body: JSON.stringify(body), ...options }
    ),
};

/** Campaign Video Assets (Story 29.2). Video bytes go straight to Storage, never through the API. */
export const campaignVideosApi = {
  list: (campaignId: string) =>
    apiFetch<VideoAssetListResponse>(`/campaigns/${campaignId}/videos`),
  startUpload: (
    campaignId: string,
    body: { filename: string; content_type: string; byte_size: number; replaces_id?: string },
  ) =>
    apiFetch<VideoUploadResponse>(`/campaigns/${campaignId}/videos/uploads`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  confirm: (campaignId: string, itemId: string) =>
    apiFetch<VideoAsset>(`/campaigns/${campaignId}/videos/${encodeURIComponent(itemId)}/confirm`, {
      method: "POST",
    }),
  remove: (campaignId: string, itemId: string) =>
    apiFetch<void>(`/campaigns/${campaignId}/videos/${encodeURIComponent(itemId)}`, { method: "DELETE" }),
};

export const dashboardApi = {
  stats: () => apiFetch<DashboardStats>("/dashboard/stats"),
  /** Needs review, Going out next and Recent results for one Client. */
  get: (clientId: string) => apiFetch<DashboardSummary>(`/clients/${encodeURIComponent(clientId)}/dashboard`),
};

export const authApi = {
  completeOnboarding: () =>
    apiFetch<{ status: string }>("/auth/complete-onboarding", { method: "POST" }),
  patchOnboardingStep: (step: number) =>
    apiFetch<{ status: string; onboarding_step: number }>("/auth/onboarding-step", {
      method: "PATCH",
      body: JSON.stringify({ step }),
    }),
};

export interface AccountMe {
  email: string;
  has_password: boolean;
}

const EXPORT_FAILED = "We could not prepare your export. Try again.";

export const accountApi = {
  getMe: () => apiFetch<AccountMe>("/account/me"),
  deleteAccount: (email: string, password: string | null) =>
    apiFetch<{ redirect_url: string }>("/account/delete", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  /** Change the password; the server re-issues this browser's session cookie. */
  changePassword: (currentPassword: string, newPassword: string) =>
    apiFetch<{ message: string }>("/account/password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    }),
  /**
   * Download the signed-in user's data export (one JSON file) as a Blob.
   *
   * Errors are APIErrors like fetchAPI's: a 401 (expired session) keeps its
   * status so the caller sends the user to log in, as for any other request.
   */
  exportData: async (): Promise<Blob> => {
    let res: Response;
    try {
      res = await fetch(`${API_BASE}/account/export`, { method: "GET", credentials: "include" });
    } catch {
      throw new APIError(EXPORT_FAILED, "NETWORK_ERROR", 0);
    }
    if (!res.ok) {
      let data: Record<string, unknown> | undefined;
      try {
        data = (await res.json()) as Record<string, unknown>;
      } catch {
        data = undefined;
      }
      throw apiErrorFromBody(data, res.status, EXPORT_FAILED);
    }
    const contentType = res.headers?.get("content-type") ?? "";
    if (!contentType.toLowerCase().startsWith("application/json")) {
      throw new APIError(EXPORT_FAILED, "UNEXPECTED_CONTENT_TYPE", res.status);
    }
    try {
      return await res.blob();
    } catch {
      throw new APIError(EXPORT_FAILED, "NETWORK_ERROR", 0);
    }
  },
};

export const subscriptionsApi = {
  getMe: () => apiFetch<SubscriptionInfo>("/subscriptions/me"),
  getStatus: () => apiFetch<{ status: string }>("/subscriptions/status"),
  createPortal: () => apiFetch<{ portal_url: string }>("/subscriptions/portal", { method: "POST" }),
  createCheckout: (plan: "starter" | "growth" | "agency") =>
    apiFetch<{ checkout_url: string }>("/subscriptions/checkout", {
      method: "POST",
      body: JSON.stringify({ plan }),
    }),
};

/** Access tokens for AI agents (Epic 35). */
// Nobody waits in "Creating" or "Revoking" for an answer that never comes.
const AGENT_TOKEN_TIMEOUT_MS = 30_000;
const AGENT_TOKEN_LIST_TIMEOUT_MS = 15_000;

export const agentTokensApi = {
  list: () =>
    apiFetch<AgentTokenListResponse>("/account/agent-tokens", {
      signal: AbortSignal.timeout(AGENT_TOKEN_LIST_TIMEOUT_MS),
    }),
  create: (data: AgentTokenCreatePayload) =>
    apiFetch<AgentTokenCreateResponse>("/account/agent-tokens", {
      method: "POST",
      body: JSON.stringify(data),
      signal: AbortSignal.timeout(AGENT_TOKEN_TIMEOUT_MS),
    }),
  revoke: (id: string) =>
    apiFetch<void>(`/account/agent-tokens/${id}`, {
      method: "DELETE",
      signal: AbortSignal.timeout(AGENT_TOKEN_TIMEOUT_MS),
    }),
};

/** AI apps that signed in to the account. */
export const connectedAppsApi = {
  list: () =>
    apiFetch<ConnectedAppListResponse>("/account/connected-apps", {
      signal: AbortSignal.timeout(AGENT_TOKEN_LIST_TIMEOUT_MS),
    }),
  disconnect: (id: string) =>
    apiFetch<void>(`/account/connected-apps/${id}`, {
      method: "DELETE",
      signal: AbortSignal.timeout(AGENT_TOKEN_TIMEOUT_MS),
    }),
};

export const deliveryTokensApi = {
  list: (clientId: string) =>
    apiFetch<DeliveryTokenListResponse>(`/clients/${clientId}/delivery-tokens`),
  create: (clientId: string, name: string, scope: DeliveryTokenScope = "read") =>
    apiFetch<DeliveryTokenCreateResponse>(`/clients/${clientId}/delivery-tokens`, {
      method: "POST",
      body: JSON.stringify({ name, scope }),
    }),
  revoke: (clientId: string, tokenId: string) =>
    apiFetch<void>(`/clients/${clientId}/delivery-tokens/${tokenId}`, { method: "DELETE" }),
};

export const publishingApi = {
  listConnections: (clientId: string) =>
    apiFetch<PlatformConnectionsResponse>(`/clients/${clientId}/connections`),
  createConnection: (clientId: string, data: ConnectionCreatePayload) =>
    apiFetch<PlatformConnectionStatus>(`/clients/${clientId}/connections`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  deleteConnection: (clientId: string, platform: string) =>
    apiFetch<void>(`/clients/${clientId}/connections/${platform}`, { method: "DELETE" }),
  /** Also ends the access at Google, and says how that went. */
  disconnectYouTube: (clientId: string) =>
    apiFetch<YouTubeDisconnected>(`/clients/${clientId}/connections/youtube`, { method: "DELETE" }),
  /** `channelId`: the channel the person was asked about; refused when another one is connected by now. */
  saveYouTubeMadeForKids: (clientId: string, madeForKids: boolean, channelId?: string | null) =>
    apiFetch<{ made_for_kids: boolean }>(`/clients/${clientId}/connections/youtube/settings`, {
      method: "PATCH",
      body: JSON.stringify({ made_for_kids: madeForKids, channel_id: channelId ?? null }),
    }),
  getWebflowCollections: (clientId: string, token: string) =>
    apiFetch<{ collections: { id: string; name: string }[] }>(
      `/clients/${clientId}/webflow/collections?token=${encodeURIComponent(token)}`
    ),
  listGitHubRepos: (clientId: string) =>
    apiFetch<{ repos: { full_name: string; private: boolean }[] }>(
      `/clients/${clientId}/connections/github/repos`
    ),
  selectGitHubRepo: (clientId: string, repoFullName: string) =>
    apiFetch<{ platform: string; connected: boolean; account_identifier: string }>(
      `/clients/${clientId}/connections/github/repo`,
      { method: "PATCH", body: JSON.stringify({ repo_full_name: repoFullName }) }
    ),
  detectFramework: (clientId: string) =>
    apiFetch<GitHubDetectionResult>(`/clients/${clientId}/connections/github/detect`, { method: "POST" }),
  setFramework: (clientId: string, framework: string, publishPath?: string) =>
    apiFetch<GitHubDetectionResult>(
      `/clients/${clientId}/connections/github/framework`,
      { method: "PATCH", body: JSON.stringify({ detected_framework: framework, ...(publishPath !== undefined ? { publish_path: publishPath } : {}) }) }
    ),
  publishGitHub: (campaignId: string, body: { mode: "pr" | "commit"; author?: string; categories?: string[]; with_blog?: boolean }) =>
    apiFetch<{ job_id: string }>(`/campaigns/${campaignId}/publish/github`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateGitHubSettings: (clientId: string, directCommitDefault: boolean) =>
    apiFetch<{ direct_commit_default: boolean }>(
      `/clients/${clientId}/connections/github/settings`,
      { method: "PATCH", body: JSON.stringify({ direct_commit_default: directCommitDefault }) }
    ),
  /** The installation this Client uses, else the last one of the account. */
  getExistingGithubInstallationId: (clientId: string) =>
    apiFetch<{ installation_id: string | null }>(
      `/connections/github/installation-id?client_id=${encodeURIComponent(clientId)}`
    ),
  /** `proof` comes from GitHub's sign-in, when the person chose one of several accounts. */
  connectGithubDirect: (clientId: string, installationId: string, proof?: string) =>
    apiFetch<{ platform: string; connected: boolean; account_identifier: string | null }>(
      `/clients/${clientId}/connections/github`,
      { method: "POST", body: JSON.stringify({ installation_id: installationId, ...(proof !== undefined ? { proof } : {}) }) }
    ),
  selectMetaPage: (clientId: string, pageId: string) =>
    apiFetch<{ connected_platforms: string[] }>(
      `/clients/${clientId}/connections/meta/select-page`,
      {
        method: "POST",
        body: JSON.stringify({ page_id: pageId }),
      }
    ),
  getLinkedInOrganizations: (clientId: string) =>
    apiFetch<{ organizations: LinkedInOrg[] }>(
      `/clients/${clientId}/connections/linkedin/organizations`
    ),
  updateLinkedInTarget: (clientId: string, payload: LinkedInTargetPayload) =>
    apiFetch<{ target: string; org_id: string | null; org_name: string | null }>(
      `/clients/${clientId}/connections/linkedin/target`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),
};

export const imagesApi = {
  upload: async (clientId: string, file: File): Promise<{ url: string; path: string }> => {
    const form = new FormData();
    form.append("file", file);
    // Do NOT set Content-Type — browser sets it with the multipart boundary automatically.
    const res = await fetch(`${API_BASE}/clients/${clientId}/images`, {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (res.status === 204) return { url: "", path: "" };
    let data: Record<string, unknown>;
    try {
      data = (await res.json()) as Record<string, unknown>;
    } catch {
      throw new APIError(`Upload failed (${res.status})`, "NETWORK_ERROR");
    }
    if (!res.ok) {
      const detail = data?.detail as Record<string, unknown> | string | undefined;
      const nestedError = typeof detail === "object" && detail !== null ? (detail as Record<string, unknown>).error : undefined;
      const errShape = (nestedError ?? data?.error) as { message?: string; code?: string } | undefined;
      const message = errShape?.message ?? (typeof detail === "string" ? detail : undefined) ?? "Upload failed.";
      const code = errShape?.code ?? "UNKNOWN_ERROR";
      throw new APIError(message, code);
    }
    return data as { url: string; path: string };
  },
};

export const roadmapsApi = {
  list: (clientId?: string) =>
    apiFetch<RoadmapListResponse>("/roadmaps" + (clientId ? `?client_id=${clientId}` : "")),
  create: (data: {
    brain_dump: string;
    client_id: string;
    linkedin_count: number;
    twitter_count: number;
    facebook_count: number;
    instagram_count: number;
    blog_enabled: boolean;
    generate_images: boolean;
    timezone?: string;
  }) =>
    apiFetch<RoadmapCreateResponse>("/roadmaps", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  get: (id: string) => apiFetch<RoadmapStatusResponse>(`/roadmaps/${id}`),
  approve: (id: string, excludedCampaignIds: string[]) =>
    apiFetch<RoadmapApproveResponse>(`/roadmaps/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({ excluded_campaign_ids: excludedCampaignIds }),
    }),
  patchConfig: (clientId: string, config: RoadmapConfig) =>
    apiFetch<{ roadmap_config: RoadmapConfig }>(`/clients/${clientId}/roadmap-config`, {
      method: "PATCH",
      body: JSON.stringify(config),
    }),
  uploadCampaignImage: async (campaignId: string, clientId: string, file: File): Promise<{ image_url: string }> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${API_BASE}/clients/${clientId}/images`, {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      let data: Record<string, unknown> = {};
      try { data = (await res.json()) as Record<string, unknown>; } catch { /* noop */ }
      const errShape = (data?.error ?? (data?.detail as Record<string, unknown>)?.error) as { message?: string; code?: string } | undefined;
      throw new APIError(errShape?.message ?? "Upload failed.", errShape?.code ?? "UPLOAD_FAILED", res.status);
    }
    const uploadData = (await res.json()) as { url: string };
    if (!uploadData?.url) {
      throw new APIError("Upload succeeded but no URL was returned.", "UPLOAD_FAILED", 200);
    }
    await apiFetch<Campaign>(`/campaigns/${campaignId}/image`, {
      method: "PATCH",
      body: JSON.stringify({ image_url: uploadData.url, image_alt: "" }),
    });
    return { image_url: uploadData.url };
  },
};

export const articlesApi = {
  /**
   * GET /articles. `search` matches the title (s28); `pageSize` is capped at 100.
   * `range` keeps the articles scheduled or published from `from` (inclusive) to
   * `to` (exclusive), both ISO times.
   */
  list: (
    clientId: string,
    status?: string,
    page = 1,
    pageSize = 50,
    search?: string,
    range?: { from: string; to: string },
  ) => {
    const q = new URLSearchParams({ client_id: clientId, page: String(page), page_size: String(pageSize) });
    if (status) q.set("status", status);
    if (search && search.trim()) q.set("q", search.trim());
    if (range) {
      q.set("from", range.from);
      q.set("to", range.to);
    }
    return apiFetch<ArticleListResponse>(`/articles?${q.toString()}`);
  },
  get: (articleId: string) => apiFetch<Article>(`/articles/${articleId}`),
  /** Write an article directly in Blog, without a Campaign. It starts hidden. */
  create: (data: { client_id: string; title: string; html?: string }) =>
    apiFetch<Article>("/articles", { method: "POST", body: JSON.stringify(data) }),
  publish: (articleId: string) => apiFetch<Article>(`/articles/${articleId}/publish`, { method: "POST" }),
  /** Schedule a hidden article, or move it to another time. `scheduledAt` carries its zone. */
  schedule: (articleId: string, scheduledAt: string) =>
    apiFetch<Article>(`/articles/${articleId}/schedule`, {
      method: "PUT",
      body: JSON.stringify({ scheduled_at: scheduledAt }),
    }),
  unschedule: (articleId: string) =>
    apiFetch<Article>(`/articles/${articleId}/schedule`, { method: "DELETE" }),
  /** Only an article that was never published and does not come from a Campaign. */
  delete: (articleId: string) => apiFetch<void>(`/articles/${articleId}`, { method: "DELETE" }),
  /**
   * `base_text_version` goes with a change of the text: the version it was written on.
   * When another text is stored by now, nothing is saved (409 ARTICLE_CHANGED_ELSEWHERE).
   */
  patch: (articleId: string, data: {
    base_text_version?: TextVersion;
    title?: string;
    html?: string;
    excerpt?: string;
    meta_description?: string;
    tags?: string[];
    category?: string;
    author?: string;
    slug?: string;
    status?: string;
    featured_image_url?: string;
    featured_image_alt?: string;
  }) =>
    apiFetch<Article>(`/articles/${articleId}`, { method: "PATCH", body: JSON.stringify(data) }),
  listRevisions: (articleId: string) =>
    apiFetch<RevisionListResponse>(`/articles/${articleId}/revisions`),
  getRevision: (articleId: string, revisionNumber: number) =>
    apiFetch<RevisionDetail>(`/articles/${articleId}/revisions/${revisionNumber}`),
  restoreRevision: (articleId: string, revisionNumber: number) =>
    apiFetch<Article>(`/articles/${articleId}/revisions/${revisionNumber}/restore`, { method: "POST" }),
};
