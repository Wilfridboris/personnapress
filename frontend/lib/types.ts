export type SubscriptionStatus =
  | "trialing"
  | "active"
  | "canceled"
  | "past_due"
  | "trial_expired"
  // Stripe statuses the webhook can store (batch 12).
  | "unpaid"
  | "incomplete"
  | "incomplete_expired"
  | "paused";

export type CampaignStatus =
  | "pending_approval"
  | "approved"
  | "published"
  | "partially_published"
  | "rejected"
  | "failed";

export type PlanTier = "starter" | "growth" | "agency";

export type Platform = "wordpress" | "webflow" | "x" | "linkedin" | "instagram" | "facebook_page" | "threads" | "youtube";

export type PostFormat =
  | "feed"
  | "poll"
  | "thread"
  | "carousel"
  | "multi_image"
  | "story"
  | "document"
  | "reel"
  | "video"
  | "short";

/** LinkedIn Document content (Story 28.9): a title, the post text, and ordered slides. */
export interface DocumentSlide {
  title: string;
  body: string;
}

export interface DocumentContent {
  title: string;
  text: string;
  slides: DocumentSlide[];
}

/** The rendered LinkedIn Document PDF for a document leg (Story 28.9). */
export interface DocumentRenderInfo {
  status: "rendering" | "ready" | "failed";
  url?: string | null;
  page_count?: number | null;
  slide_count?: number | null;
  byte_size?: number | null;
  rendered_at?: string | null;
  error?: string | null;
  /** True when the slides changed after the PDF was made. */
  stale?: boolean;
  /**
   * Story 28.11: the plain sentence to show when `stale` is true, read from the
   * API so the stale wording has one source (the backend).
   */
  stale_message?: string | null;
  /** Characters the slide font cannot draw (shown as a question mark). */
  replaced_characters?: number;
  /**
   * The Client name drawn on the PDF's cover and footer, or null when the PDF
   * has none (made before names were drawn, or a name the font cannot draw).
   */
  client_name?: string | null;
  /** Story 28.10: the Document post is live on LinkedIn. */
  published?: boolean;
  /** Story 28.10: the LinkedIn post link once published. */
  permalink?: string | null;
  /** Story 28.10: the plain reason the last publish failed. */
  publish_error?: string | null;
}

/** Formats whose post holds an ordered media selection (Stories 28.2 and 28.6). */
export type MediaPostFormat = Extract<PostFormat, "carousel" | "multi_image" | "story">;

export const MEDIA_POST_FORMATS: readonly MediaPostFormat[] = ["carousel", "multi_image", "story"];

export function isMediaPostFormat(format: string | null | undefined): format is MediaPostFormat {
  return (MEDIA_POST_FORMATS as readonly string[]).includes(format ?? "");
}

/**
 * Formats whose post is exactly one of the Campaign's videos (Epic 29): the
 * Instagram Reel (Story 29.4) and the Facebook Reel (Story 29.6) on the `reel`
 * key, the X Video and LinkedIn Video posts (Stories 29.8 and 29.9) on the
 * `video` key, and the YouTube Short (Story 32-5) on the `short` key (mirrors `SINGLE_VIDEO_PAIRS` in the backend). Their leg uses
 * the video picker, never the image Media Items manager.
 */
export type SingleVideoPostFormat = Extract<PostFormat, "reel" | "video" | "short">;

export const SINGLE_VIDEO_POST_FORMATS: readonly SingleVideoPostFormat[] = ["reel", "video", "short"];

export function isSingleVideoPostFormat(format: string | null | undefined): format is SingleVideoPostFormat {
  return (SINGLE_VIDEO_POST_FORMATS as readonly string[]).includes(format ?? "");
}

/**
 * Legs whose one item may be an image OR a video: the Instagram Story (Story
 * 29.5) and the Facebook Story (Story 29.7). The server decides by the
 * selected item's media type. Mirrors `VIDEO_OR_IMAGE_PAIRS` in the backend.
 */
export const IMAGE_OR_VIDEO_LEGS: readonly (readonly [string, PostFormat])[] = [
  ["instagram", "story"],
  ["facebook_page", "story"],
];

export function takesImageOrVideo(platform: string, format: string | null | undefined): boolean {
  return IMAGE_OR_VIDEO_LEGS.some(([p, f]) => p === platform && f === format);
}

/**
 * Legs whose ORDERED selection mixes the Campaign's images and ready videos:
 * the Threads Carousel (Story 29.10). Mirrors `MIXED_MEDIA_PAIRS` in the backend.
 */
export const MIXED_MEDIA_LEGS: readonly (readonly [string, PostFormat])[] = [["threads", "carousel"]];

export function takesMixedMedia(platform: string, format: string | null | undefined): boolean {
  return MIXED_MEDIA_LEGS.some(([p, f]) => p === platform && f === format);
}

/** Reel content (Story 29.4): the caption and whether the Reel also shows in the Feed. */
export interface ReelContent {
  caption: string;
  share_to_feed?: boolean;
  slides?: null;
}

export type ShortVisibility = "public" | "unlisted" | "private";

/** YouTube Short content (Story 32-5). `caption` is the description. */
export interface ShortContent {
  title: string;
  caption: string;
  visibility: ShortVisibility;
  /** Null until the person answers it for this post: the channel's own answer counts then. */
  made_for_kids: boolean | null;
  altered_content: boolean;
  slides?: null;
}

/**
 * Carousel (Instagram) and multi-image (X, LinkedIn) content (Story 28.2).
 * `slides` is index-aligned with the leg's `media_refs`.
 */
export interface CarouselSlide {
  caption?: string | null;
}

export interface CarouselContent {
  caption: string;
  slides?: CarouselSlide[] | null;
}

/** Inclusive media count range for a media format, read from the API. */
export interface MediaLimits {
  min_items: number;
  max_items: number;
  /**
   * Per-image text limit (Story 28.3). Instagram Carousel publishes per-image
   * text as alt text capped at 1,000 characters; absent means the platform
   * text limit applies.
   */
  slide_caption_max_chars?: number | null;
  /** Plain-language note about where per-image text is published, if anywhere special. */
  slide_caption_hint?: string | null;
  /**
   * False for image-only formats (Stories, Story 28.6): the platform shows no
   * caption and no per-image text, so the editor shows `text_note` instead.
   */
  text_supported?: boolean;
  text_note?: string | null;
}

/**
 * Video rules for a leg's format (Story 29.1), read from the backend
 * constraint-map. The upload control shows `summary` and these numbers up
 * front and never keeps its own copy. A null number is not enforced.
 * `complete` is false while the format's rules are not all known.
 */
export interface VideoLimits {
  label: string;
  containers: string[];
  container_summary: string;
  video_codecs: string[];
  audio_codecs: string[];
  min_duration_seconds: number | null;
  max_duration_seconds: number | null;
  min_bytes: number | null;
  max_bytes: number | null;
  min_aspect_ratio: number | null;
  max_aspect_ratio: number | null;
  recommended_aspect_ratio: string | null;
  min_width: number | null;
  max_width: number | null;
  min_height: number | null;
  max_height: number | null;
  min_frame_rate: number | null;
  max_frame_rate: number | null;
  complete: boolean;
  summary: string[];
}

/** Facts the server verified from the stored video's byte ranges (Story 29.2). */
export interface VideoAssetMetadata {
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  rotation: number;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  frame_rate: number | null;
  byte_size: number | null;
  has_audio: boolean;
}

/** Whether one Video Asset fits one connected video format (Story 29.2). */
export interface VideoFormatFit {
  platform: string;
  post_format: string;
  label: string;
  fits: boolean;
  messages: string[];
  blocker: string | null;
}

/** A user-provided video attached to a Campaign (Story 29.2). */
export interface VideoAsset {
  id: string;
  /** "removed": deleted from storage after it was posted (Story 36-9). It has no `url` then. */
  status: "pending" | "ready" | "removed";
  url: string | null;
  filename: string | null;
  created_at: string;
  expires_at: string | null;
  /** When the file was deleted; only on a removed video. */
  removed_at?: string | null;
  /** When a ready video will be deleted; only while no post needs it any more. */
  deletes_at?: string | null;
  metadata: VideoAssetMetadata | null;
  fits: VideoFormatFit[];
}

export interface VideoUploadLimits {
  max_bytes: number;
  containers: string[];
  container_summary: string;
  mime_types: string[];
  extensions: string[];
  max_items: number;
}

export interface VideoTargetFormat {
  platform: string;
  post_format: string;
  limits: VideoLimits;
  blocker: string | null;
}

export interface VideoAssetListResponse {
  items: VideoAsset[];
  upload_limits: VideoUploadLimits;
  formats: VideoTargetFormat[];
}

/** One signed, resumable upload to a server-chosen Storage path. */
export interface VideoUploadTicket {
  endpoint: string;
  bucket: string;
  object_name: string;
  token: string;
  content_type: string;
  chunk_size: number;
  expires_at: string;
  api_key: string | null;
}

export interface VideoUploadResponse {
  item: VideoAsset;
  upload: VideoUploadTicket;
}

/** One image in the Campaign media pool (Story 28.2). */
export interface MediaItem {
  id: string;
  url: string;
  alt: string | null;
  media_type: string;
  position: number;
  created_at: string;
  /** Set by the alt text PATCH (s24): the Campaign status after the change. */
  campaign_status?: CampaignStatus | null;
}

export interface MediaSelectionItem {
  media_item_id: string;
  caption?: string | null;
}

export interface ThreadPost {
  text: string;
}

export interface ThreadContent {
  posts: ThreadPost[];
}

export interface PollContent {
  question: string;
  options: string[];
  duration_minutes: number;
}

/**
 * Pre-publish format validation result for one leg (Story 27.8).
 * Derived by the backend authority; the frontend consumes it and never
 * re-derives the Phase 1 rules in TypeScript.
 */
export interface PostValidation {
  valid: boolean;
  messages: string[];
  /**
   * Non-blocking notes (FN-8), such as a non-JPEG image on an Instagram
   * Carousel or Story. Never part of `valid`; older responses omit it.
   */
  warnings?: string[];
}

/**
 * Who shares an Instagram Trial Reel with everyone (Story 36-8): the customer
 * in the Instagram app (`manual`), or Instagram when it does well (`auto`).
 */
export type TrialReelChoice = "manual" | "auto";

export interface CampaignPostFormatState {
  platform: string;
  post_format: PostFormat;
  available_formats: PostFormat[];
  locked: boolean;
  /** Rich-format drafted content (Story 27.7), present once drafting completes. */
  content?: ThreadContent | PollContent | CarouselContent | DocumentContent | ReelContent | ShortContent | Record<string, never> | null;
  status?: string | null;
  /** In-flight format_generation job to poll, when a draft is running. */
  job_id?: string | null;
  /** Phase 1 pre-publish validation for this leg (Story 27.8). */
  validation?: PostValidation | null;
  /** Ordered media item ids for this post (Story 28.2). */
  media_refs?: string[];
  /** Media count range for a media format, null otherwise (Story 28.2). */
  media_limits?: MediaLimits | null;
  /**
   * Video rules for a format that takes a video (Story 29.1), null otherwise.
   * On a Story leg it applies only when the selected item is a video; an
   * image Story uses `media_limits`.
   */
  video_limits?: VideoLimits | null;
  /** False when the format is selectable but has no publisher yet. */
  publish_ready?: boolean;
  /** Formats the platform can publish today; others show "Publishing soon". */
  publishable_formats?: PostFormat[];
  /** LinkedIn Document PDF state (Story 28.9); null for every other format. */
  document?: DocumentRenderInfo | null;
  /** Durable video publish state (Story 29.3); null when there is nothing to report. */
  publish_activity?: PublishActivity | null;
  /** The media title a LinkedIn Video leg will send (Story 29.11); null for every other leg. */
  video_title?: string | null;
  /** False when the user removed this platform from the Campaign (s20); every publish skips it. */
  included?: boolean;
  /** The limits of each publishable format of this platform (s20), for the format hint. */
  format_limits?: FormatLimits[];
  /** Where the published post lives (s23); null until published. */
  permalink?: string | null;
  /** When the post was published, naive UTC ISO (s23); read it with `asUtcDate`. */
  published_at?: string | null;
  /**
   * The plain reason this post's last publish failed (s23): the leg's own
   * reason, or the last publish job's result in plain copy. Null when the
   * post did not fail.
   */
  publish_error?: string | null;
  /**
   * The Campaign status after this request (s24). A content edit to an
   * Approved Campaign returns it to `pending_approval`; the page shows the
   * re-review alert when it changes.
   */
  campaign_status?: CampaignStatus | null;
  /** The Campaign image that is this video's cover (Story 36-8); null without one. */
  cover_media_id?: string | null;
  /** The moment of the video the cover was taken from; null for an image of the customer's own. */
  cover_offset_ms?: number | null;
  /** Instagram Reel only: shared as a Trial Reel; null for a normal Reel. */
  trial?: TrialReelChoice | null;
  /** True when this platform and format take a cover. */
  takes_cover?: boolean;
  /** True when the post went out without the cover that was chosen for it. */
  cover_left_out?: boolean;
  /** Published on YouTube, which was still processing the video (Story 32-5): it may take a while to appear. */
  still_processing?: boolean;
  /** YouTube only (Story 32-6): what it was told about children, once the Short is out or may be. Null when nobody knows. */
  sent_made_for_kids?: boolean | null;
  /** YouTube only: a video it refused. `on_post`: the one on the post now; else the last failure is about one that is gone. */
  refused_video?: { reason: string; on_post: boolean } | null;
}

/** A platform's poll rules, from the backend `POLL_LIMITS` (s20). */
export interface PollLimitsInfo {
  min_options: number;
  max_options: number;
  max_question_chars: number;
  max_option_chars: number;
  /** The duration a new Poll is saved with when none is saved yet. */
  default_duration_minutes: number;
}

/** One publishable format's limits (s20): media count, video rules, poll rules. */
export interface FormatLimits {
  post_format: PostFormat;
  media_limits?: MediaLimits | null;
  video_limits?: VideoLimits | null;
  poll?: PollLimitsInfo | null;
  /** The most parts a Thread of this platform holds; null when there is no cap. */
  max_parts?: number | null;
}

/** Where a leg's durable video publish stands (Story 29.3). */
export interface PublishActivity {
  phase: "uploading" | "processing" | "published" | "failed" | "timed_out";
  in_flight: boolean;
  percent?: number | null;
  reason?: string | null;
  next_check_at?: string | null;
}

export interface User {
  id: string;
  email: string;
  google_sub: string | null;
  stripe_customer_id: string | null;
  verified: boolean;
  created_at: string;
}

export interface Client {
  id: string;
  user_id: string;
  name: string;
  website_url: string | null;
  brand_voice_profile: ExpandedBrandVoiceProfile | null;
  created_at: string;
  updated_at: string;
}

export interface RoadmapConfig {
  linkedin_count: number;
  twitter_count: number;
  facebook_count: number;
  instagram_count: number;
  blog_enabled: boolean;
  images_enabled: boolean;
  // The browser's IANA zone; the plan's slot hours run in it.
  timezone?: string;
}

export interface VoiceSample {
  text: string;
  source: "scrape" | "questionnaire" | "transcript";
  added_at: string;
}

export interface ClientResponse {
  id: string;
  name: string;
  website_url: string | null;
  brand_voice_profile: ExpandedBrandVoiceProfile | null;
  voice_samples: VoiceSample[] | null;
  job_id: string | null;
  campaign_count: number;
  created_at: string;
  ingestion_failed?: boolean;
  ingestion_no_content?: boolean;
  ingestion_error?: string | null;
  roadmap_config?: RoadmapConfig | null;
}

export type RoadmapStatus = "pending" | "generating" | "ready" | "approved" | "failed";

export interface RoadmapCampaignSummary {
  id: string;
  campaign_type: string;
  platform_hint: string;
  x_post: string | null;
  linkedin_post: string | null;
  facebook_post: string | null;
  instagram_caption: string | null;
  blog_title: string | null;
  image_url: string | null;
  image_alt?: string | null;
  status: string;
  scheduled_for: string | null;
  angle?: string | null;
  /** Approve would schedule this post now (a waiting post of a ready plan). */
  schedulable?: boolean;
  /** The lane this post is written for (batch 13 s40); null for a post with no known lane (Post only). */
  platform?: RoadmapPostPlatform | null;
  /** The active format of the post's leg; "feed" when it has none. */
  post_format?: string;
  /** The selected video when the format takes one, else null. */
  video?: RoadmapPostVideo | null;
  /** The backend fit of the selected video in its format (ready videos only), else null. */
  fit?: RoadmapPostVideoFit | null;
  /** The formats this lane may switch to, "feed" first. */
  video_formats?: string[];
  /** As on `Campaign`: sent with no answer, so the post may be live. */
  unknown_result_platforms?: string[];
}

export type RoadmapPostPlatform = "linkedin" | "x" | "facebook_page" | "instagram" | "blog";

export interface RoadmapPostVideo {
  id: string;
  url: string | null;
  thumbnail_url?: string | null;
  /** "pending" while the upload is checked, "ready" once verified, "removed" once deleted. */
  status: string;
  duration_seconds?: number | null;
  width?: number | null;
  height?: number | null;
}

export interface RoadmapPostVideoFit {
  fits: boolean;
  /** The backend's plain reasons when the video does not fit; empty when it fits. */
  messages: string[];
  /** Why the format cannot take videos yet, else null. */
  blocker: string | null;
}

export interface RoadmapUnscheduledPost {
  campaign_id: string;
  /** The backend's plain sentence, e.g. "Reels need a vertical video (9:16)." */
  reason: string;
}

export interface RoadmapApproveResponse {
  scheduled_count: number;
  excluded_count: number;
  /** Posts approved without a job: no connected account or blog, or no slot left in the week. */
  unscheduled_count: number;
  /** Posts left out for their video (missing, not ready or unfit); they stay in Needs review. Never overlaps unscheduled_count. */
  unscheduled: RoadmapUnscheduledPost[];
}

export interface RoadmapStatusResponse {
  id: string;
  client_id: string;
  status: RoadmapStatus;
  error_message: string | null;
  generate_images: boolean;
  skip_blog: boolean;
  week_start_date: string | null;
  campaigns: RoadmapCampaignSummary[];
}

export interface RoadmapCreateResponse {
  roadmap_id: string;
  job_id: string;
}

export interface RoadmapListItem {
  id: string;
  status: string;
  week_start_date: string | null;
  campaign_count: number;
  created_at: string;
}

export interface RoadmapListResponse {
  items: RoadmapListItem[];
}

export type BrandVoiceProfileStatus = "ready" | "analyzing" | "incomplete";

export interface ClientListItem {
  id: string;
  name: string;
  website_url: string | null;
  brand_voice_profile_status: BrandVoiceProfileStatus;
  campaign_count: number;
  brand_voice_profile?: ExpandedBrandVoiceProfile | null;
}

export interface ClientListResponse {
  clients: ClientListItem[];
  plan_at_limit: boolean;
  plan_tier: string;
  client_limit: number;
}

export interface BrandVoiceCadence {
  avg_sentence_length: number;
  variation_pattern: string;
  paragraph_structure: string;
}

export interface BrandVoiceProfile {
  tone: string[];
  cadence: BrandVoiceCadence;
  banned_jargon: string[];
  target_audience?: string | null;
}

export interface ExpandedBrandVoiceProfile {
  // Legacy fields (preserved)
  tone?: string[];
  cadence?: { avg_sentence_length: number; variation_pattern: string; paragraph_structure: string };
  banned_jargon?: string[];
  target_audience?: string | null;
  // Computed (read-only)
  sentence_length_avg?: number;
  sentence_rhythm?: "uniform" | "varied";
  paragraph_density?: "airy" | "moderate" | "dense";
  contraction_frequency?: "never" | "occasional" | "frequent";
  list_preference?: "rarely" | "sometimes" | "often";
  low_confidence?: boolean;
  // Story 26.2: micro-style computed fields
  casing_style?: "standard" | "mixed" | "lowercase_leaning";
  comma_density?: "light" | "moderate" | "heavy";
  exclamation_frequency?: "never" | "rare" | "frequent";
  ellipsis_usage?: boolean;
  parenthetical_usage?: "rare" | "occasional" | "frequent";
  sentence_length_stdev?: number;
  // Qualitative identity
  pronoun_preference?: "first_person" | "second_person" | "mixed";
  formality_scale?: number;
  humor_style?: "none" | "dry" | "playful" | "self_deprecating";
  vocabulary_complexity?: "plain" | "mixed" | "technical";
  // Qualitative patterns
  example_style?: "analogy" | "data" | "story" | "direct";
  specificity_preference?: "concrete_numbers" | "vague_quantifiers" | "mixed";
  opening_pattern?: "question" | "bold_claim" | "anecdote" | "stat" | "problem";
  closing_pattern?: "cta" | "question" | "summary" | "one_liner" | "none";
  header_style?: "question" | "command" | "statement" | "mixed";
  post_structure_template?: string;
  // Anchors
  signature_phrases?: string[];
  voice_anchor_sentences?: string[];
  anti_pattern_example?: string;
  // Synthesized
  voice_brief?: string;
}

export interface QuestionnairePayload {
  tone_sliders: {
    formal_casual: number;
    professional_friendly: number;
    concise_elaborate: number;
  };
  sample_texts: string[];
  reference_urls: string[];
}

export interface PublishJobInfo {
  id: string;
  attempt_count: number;
  error_details: string | null;
  status: string;
}

/** One time at which posts of a Campaign go out (naive UTC). */
export interface ScheduleRun {
  scheduled_at: string;
  /** `[]` means all connected platforms; null means the list is not known. */
  platforms: string[] | null;
}

export interface Campaign {
  id: string;
  client_id: string;
  client_name?: string | null;
  generation_job_status: string | null;
  published_platforms?: string[];
  brain_dump: string;
  blog_html: string | null;
  x_post: string | null;
  linkedin_post: string | null;
  instagram_caption: string | null;
  facebook_post: string | null;
  threads_post: string | null;
  image_url: string | null;
  image_alt: string | null;
  status: CampaignStatus;
  voice_score: VoiceScore | null;
  rejection_reason: string | null;
  scheduled_at: string | null;
  image_regen_count: number;
  campaign_type: "blog_full" | "social_only";
  skip_image: boolean;
  github_pr_url: string | null;
  roadmap_id: string | null;
  generation_mode?: CampaignGenerationMode | null;
  /** Where the Campaign came from (Story 31.10); null for a normal Campaign. */
  origin?: CampaignOrigin | null;
  created_at: string;
  updated_at: string;
  publish_job?: PublishJobInfo | null;
  /** Plain reason the last publish failed as a whole, not one platform (s23, detail response only). */
  publish_failure_reason?: string | null;
  /**
   * Platforms whose post was sent with no answer, on any publish of this
   * Campaign: a person says "It is live" or posts it again. On the detail and
   * the Content list ([] while a publish runs, absent from an older server).
   */
  unknown_result_platforms?: string[];
  article_id?: string | null;
  article_slug?: string | null;
  article_status?: ArticleStatus | null;
  /**
   * When the Blog article goes out (naive UTC), only while it waits.
   * `scheduled_at` is the time of the social posts.
   */
  article_scheduled_at?: string | null;
  /** Why the Blog lost its time without going out (detail response only). */
  article_unscheduled_reason?: UnscheduledReason | null;
  /**
   * Platforms a pending scheduled publish will post to (detail response only).
   * `[]` means all connected platforms; null means not scheduled or not known.
   */
  scheduled_platforms?: string[] | null;
  /**
   * Every time posts still go out, the next first (detail response only).
   * `scheduled_at` is the first of them. The Blog has its own time.
   */
  schedule_runs?: ScheduleRun[];
  /**
   * True when the Blog has no time of its own and goes live with the first
   * post, false when it stays out. Null or absent: not known, never guess it.
   */
  with_blog?: boolean | null;
  /**
   * The platforms whose post is being sent right now, or waits for an automatic
   * retry; [] when nothing is sent. Absent from an older server.
   */
  publishing_platforms?: string[];
  /**
   * Platforms whose post failed, also while others still wait for their time.
   * None that is out, was removed or may be live. On the detail and the Content list.
   */
  failed_platforms?: string[];
  /** Connected social platforms removed from this Campaign (s20); publishing skips them. */
  excluded_platforms?: string[];
}

export interface VoiceScoreDimensions {
  tone_score: number | null;
  cadence_score: number | null;
  jargon_violations: number | null;
}

export interface VoiceScore {
  tone_score: number;
  cadence_score: number;
  jargon_violations: number;
  seo_bluf_present?: boolean;
  seo_h2_count?: number;
  seo_faq_present?: boolean;
  seo_fluff_detected?: boolean;
  authored_passages_preserved?: boolean;
  tags?: string[];
  /** Repair loop fields added by the fidelity repair feature (additive; absent on legacy scores) */
  repaired?: boolean;
  initial?: VoiceScoreDimensions;
  final?: VoiceScoreDimensions;
}

export type CampaignGenerationMode = "generate" | "assist";

/**
 * Where a Campaign came from: an exported clip (Story 31.10) or "Post my media"
 * (batch 10). Both have their post text written by a copy job (`copy_job_id`).
 */
export interface CampaignOrigin {
  type: "clip" | "media";
  clip_id?: string | null;
  recording_id?: string | null;
  title?: string | null;
  copy_job_id: string | null;
  /** The platforms that get a post (clip since 31.12, media). */
  platforms?: string[] | null;
  /** Media only: how many files were posted. */
  item_count?: number | null;
  /** Media only: the staged ids of the files (sorted), for idempotent create. */
  staged_ids?: string[] | null;
}

// ── Post my media (batch 10) ─────────────────────────────────────────────────

/** A staged file is described only by its server-signed `token` (24 hours). */
export type StagedMediaKind = "image" | "video";

/** `POST /clients/{id}/media-staging/images` */
export interface StagedImage {
  token: string;
  kind: "image";
  /** Public preview URL of the staged image. */
  url: string;
  name: string;
  staged_id: string;
  /** ISO time the token and the staged file expire. */
  expires_at: string;
}

/** `POST /clients/{id}/media-staging/videos/uploads` */
export interface StagedVideoUpload {
  staged_id: string;
  /** Resumable upload ticket: pass to `uploadVideoResumable`. */
  upload: VideoUploadTicket;
  /** Send to the confirm route after the upload ends; also deletes an unconfirmed upload. */
  upload_token: string;
  expires_at: string;
}

/** `POST /clients/{id}/media-staging/videos/{staged_id}/confirm` */
export interface StagedVideo {
  token: string;
  kind: "video";
  status: "ready";
  name: string;
  staged_id: string;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  expires_at: string;
}

export interface MediaFormatOption {
  post_format: PostFormat;
  /** "Reel", "Video", "Story", "Post", "Carousel", "Multi-image". */
  label: string;
}

/** One connected platform in "Choose where it goes". */
export interface MediaPlanRow {
  platform: string;
  /** "Instagram", "LinkedIn", "X", "Facebook", "Threads". */
  label: string;
  /** The format the app chose (tick the row), or null when nothing fits. */
  chosen_format: PostFormat | null;
  /** Every format the media fits, best first (empty when nothing fits). */
  formats: MediaFormatOption[];
  /**
   * The platform can post the text without the media. Offer "Text only" only when
   * `formats` is empty: the server refuses text only for a row whose media fits.
   */
  text_only: boolean;
  /** Plain sentence when nothing fits, e.g. "Threads: this video is 6:10; Threads takes up to 5:00." */
  reason: string | null;
}

/** `POST /clients/{id}/media-campaigns/plan` */
export interface MediaPlanResponse {
  platforms: MediaPlanRow[];
  /** Social platforms not connected for this Client. */
  unconnected: { platform: string; label: string }[];
}

/** `POST /clients/{id}/media-campaigns` (idempotent: 200 with the existing Campaign on a repeat). */
export interface MediaCampaignCreate {
  /** Ready tokens in upload order. */
  items: string[];
  /** Platforms that get the media, each with one of its row's `formats`. At least one. */
  platforms: { platform: string; post_format: PostFormat }[];
  /** Platforms that get the post text alone (rows with `text_only`). */
  text_only: string[];
  /** "Anything to say about it?", 0 to 2,000 characters (`MEDIA_NOTE_MAX_CHARS`). */
  note: string;
}

/** Same limits as the server (`schemas/media_campaign.py`). */
export const MEDIA_NOTE_MAX_CHARS = 2000;
export const MEDIA_BATCH_IMAGE_CAP = 20;
export const MEDIA_BATCH_VIDEO_CAP = 5;

export interface MediaCampaignCreated {
  campaign_id: string;
  job_id: string;
}

export interface CampaignCreate {
  client_id: string;
  brain_dump: string;
  target_keyword?: string | null;
  secondary_keywords?: string | null;
  target_audience?: string | null;
  campaign_type?: "blog_full" | "social_only";
  skip_image?: boolean;
  target_word_count?: "300-500" | "600-1000" | "1500-2500" | null;
  article_template?: "standard" | "how-to" | "listicle" | "thought-leadership" | null;
  generation_mode?: CampaignGenerationMode | null;
}

export interface Job {
  id: string;
  campaign_id: string | null;
  client_id: string | null;
  job_type: string;
  status: string;
  scheduled_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  attempt_count: number;
  error_details: string | null;
  result?: Record<string, unknown> | null;
  created_at: string;
}

export interface FileItem {
  filename: string;
  size: number;
}

export interface FileUploadedItem {
  filename: string;
  size: number;
  path: string;
}

export interface FileUploadError {
  filename: string;
  error: string;
}

export interface FileUploadResponse {
  uploaded: FileUploadedItem[];
  errors: FileUploadError[];
}

export interface FileListResponse {
  files: FileItem[];
  count: number;
  limit: number;
}

export interface DashboardStats {
  total_campaigns: number;
  pending_approval: number;
  published_this_month: number;
  total_clients: number;
}

/**
 * GET /clients/{client_id}/dashboard: what goes out at one time. A Campaign's
 * posts, its Blog, both at once, or an article written directly in Blog. A
 * Campaign whose posts and Blog go out at different times has two rows.
 */
export interface DashboardScheduledItem {
  /** Null for an article written directly in Blog. */
  campaign: Campaign | null;
  /** Set when the Blog goes out; `platforms` then has "headless". */
  article: { id: string; title: string } | null;
  /** Naive UTC; parse with asUtcDate. */
  scheduled_at: string;
  /** The platforms it goes out to; "all connected" is already resolved. */
  platforms: string[];
  /** The Campaign's social posts go out too; their platforms can be unknown. */
  has_social_posts?: boolean;
}

/** The Campaign fields that name it (see CampaignTitleSource). */
export type DashboardCampaignTitle = Pick<
  Campaign,
  "blog_html" | "x_post" | "linkedin_post" | "facebook_post" | "instagram_caption" | "threads_post"
> & { origin?: Campaign["origin"] };

/** One published post. */
export interface DashboardRecentResult {
  campaign_id: string;
  campaign: DashboardCampaignTitle;
  platform: string;
  post_format: PostFormat;
  /** Naive UTC; parse with asUtcDate. */
  published_at: string | null;
  permalink: string | null;
}

/** GET /clients/{client_id}/dashboard: the Dashboard summary for one Client. */
export interface DashboardSummary {
  has_campaigns: boolean;
  needs_review: { items: Campaign[]; total: number };
  going_out_next: DashboardScheduledItem[];
  recent_results: DashboardRecentResult[];
}

export interface PlanLimits {
  clients: number;
  campaigns: number;
  image_gens: number;
  roadmaps: number;
}

export interface GitHubDetectionResult {
  detected_framework: string;
  publish_path: string;
  confidence: "high" | "medium" | "low";
  signals: string[];
  candidates: Array<{ framework: string; publish_path: string; signals: string[] }>;
}

export interface LinkedInOrg {
  id: string;
  name: string;
  follower_count: number;
}

export interface LinkedInTargetPayload {
  target: "personal" | "organization";
  org_id?: string;
  org_name?: string;
}

export interface PlatformConnectionStatus {
  platform: "wordpress" | "webflow" | "x" | "linkedin" | "github_pages" | "instagram" | "facebook_page" | "threads" | "youtube";
  connected: boolean;
  account_identifier?: string;
  /** The GitHub account PersonPress is installed on, once a sign-in named it. */
  github_account?: string | null;
  connected_via?: "wordpress-com";
  github_detection?: GitHubDetectionResult | null;
  direct_commit_default?: boolean;
  linkedin_target?: "personal" | "organization";
  linkedin_org_name?: string;
  linkedin_org_capable?: boolean;
  linkedin_member_capable?: boolean;
  /** YouTube only: the connected channel. A channel can have no handle. */
  channel_id?: string | null;
  channel_title?: string | null;
  channel_handle?: string | null;
  /** YouTube only: the answer for this channel; null until the person answers. */
  made_for_kids?: boolean | null;
  /** YouTube only: another client of this person has the same channel. */
  channel_shared?: boolean;
  /** YouTube only: another client of this person has a YouTube channel, this one or another. */
  youtube_on_other_client?: boolean;
  /**
   * Connection health (s33). Present on connected items only. "reconnect_needed"
   * wins over "missing_permission"; unknown permissions are never missing.
   */
  health?: ConnectionHealth;
  /** Why a new sign-in is needed; null unless `health` is "reconnect_needed". */
  reconnect_reason?: ConnectionReconnectReason | null;
  /** When the stored token stops working (ISO-8601 UTC); null when renewable or unknown. */
  token_expires_at?: string | null;
  /** Plain names of the missing permissions, e.g. "Upload media to X"; [] when none. */
  missing_permissions?: string[];
}

/** Health of a connected platform (s33, kit 2.7 connection statuses). */
export type ConnectionHealth = "connected" | "reconnect_needed" | "missing_permission";

/**
 * Why a connection needs a new sign-in: the token passed its expiry ("expired"),
 * PersonPress could not renew it ("refresh_failed"), or the platform refused a
 * publish as signed out ("signed_out").
 */
export type ConnectionReconnectReason = "expired" | "refresh_failed" | "signed_out";

/** GET /clients/{id}/connections. */
export interface PlatformConnectionsResponse {
  items: PlatformConnectionStatus[];
  /** The backend LINKEDIN_ORG_POSTING_ENABLED flag (Company Page posting available). */
  linkedin_org_posting_enabled: boolean;
  /** The server has the keys for connecting YouTube; a missing value counts as no. */
  youtube_available?: boolean;
}

/** What Google said when YouTube was disconnected; "kept" when another client uses the channel. */
export interface YouTubeDisconnected {
  google: "revoked" | "kept" | "not_confirmed";
}

export interface ConnectionCreatePayload {
  platform: string;
  // WordPress
  site_url?: string;
  credential?: string;
  username?: string;
  // Webflow
  token?: string;
  collection_id?: string;
}

/** Where a Campaign came from (s25). "media" is reserved for s29. */
export type CampaignSource = "clip" | "plan" | "media" | "notes";

/**
 * One post on a Content list row (s25). `status` is the stored post status, "failed" also
 * for a platform in the Campaign's `unknown_result_platforms`;
 * `scheduled_at` is this post's own time while it waits, a failed one's new time too;
 * `permalink` and `published_at` are set once it is published (naive UTC, parse with asUtcDate).
 */
export interface CampaignListPost {
  platform: string;
  post_format: PostFormat;
  status: "pending" | "published" | "failed";
  permalink: string | null;
  published_at: string | null;
  scheduled_at: string | null;
  /** When a post that may be live was sent (its platform never answered). Not a publish time. */
  sent_at?: string | null;
}

/** The row thumbnail: an image with its URL, or a video tile (no poster, with its duration). */
export interface CampaignThumbnail {
  kind: "image" | "video";
  url: string | null;
  alt: string | null;
  duration_seconds: number | null;
}

/**
 * A GET /campaigns row (s25). `title` is the server-derived campaignListTitle.
 * `published_at` is the first publish time (never updated_at), null when never published.
 * `posts` lists only where a published Campaign actually went.
 * GET /campaigns only; Dashboard rows stay plain `Campaign`.
 */
export interface CampaignListItem extends Campaign {
  title: string;
  source: CampaignSource;
  published_at: string | null;
  posts: CampaignListPost[];
  thumbnail: CampaignThumbnail | null;
}

export interface CampaignListResponse {
  items: CampaignListItem[];
  total: number;
}

export interface SubscriptionResponse {
  plan_tier: PlanTier;
  status: string;
  campaigns_used: number;
  clients_count: number;
  image_gen_used: number;
  roadmaps_used: number;
  billing_cycle_start: string;
  billing_cycle_end: string;
  plan_limits: PlanLimits;
}

export type SubscriptionInfo = SubscriptionResponse;

export type DeliveryTokenScope = "read" | "write";

export interface DeliveryToken {
  id: string;
  name: string;
  token_prefix: string;
  scope: DeliveryTokenScope;
  created_at: string;
  last_used_at: string | null;
  revoked: boolean;
}

export interface DeliveryTokenListResponse {
  items: DeliveryToken[];
}

export interface DeliveryTokenCreateResponse {
  id: string;
  name: string;
  token_prefix: string;
  scope: DeliveryTokenScope;
  created_at: string;
  token: string;
}

export type AgentTokenScope = "draft" | "full";

/** An access token an AI app uses to work in the account. The raw token is never part of it. */
export interface AgentToken {
  id: string;
  name: string;
  token_prefix: string;
  scope: AgentTokenScope;
  /** null: no expiry. */
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
}

export interface AgentTokenListResponse {
  items: AgentToken[];
}

export interface AgentTokenCreatePayload {
  name: string;
  scope: AgentTokenScope;
  /** null: no expiry. */
  expires_in_days: 30 | 90 | 365 | null;
}

export interface AgentTokenCreateResponse extends AgentToken {
  /** The raw token. Only this answer has it: never cache or store it. */
  token: string;
}

/** Where an AI app sends the browser back to. For "app", `host` is the scheme of its link. */
export interface RedirectPlace {
  kind: "web" | "computer" | "app";
  host: string;
  /** Only for "app": what follows the scheme, when a person can read something in it. */
  path?: string;
}

/** An AI app that signed in to the account (35-5). */
export interface ConnectedApp {
  id: string;
  /** What the app calls itself. */
  name: string | null;
  redirect: RedirectPlace;
  scope: AgentTokenScope;
  created_at: string;
  last_used_at: string | null;
  /** Unused for too long: it has no access. */
  expired: boolean;
}

export interface ConnectedAppListResponse {
  items: ConnectedApp[];
}

export interface Subscription {
  id: string;
  user_id: string;
  stripe_sub_id: string;
  plan_tier: PlanTier;
  status: string;
  campaigns_used: number;
  clients_count: number;
  image_gen_used: number;
  billing_cycle_start: string;
  billing_cycle_end: string;
  created_at: string;
  updated_at: string;
}

// ── Article types ────────────────────────────────────────────────────────────

export type ArticleStatus = "published" | "hidden";

/** Where an article comes from: a Campaign, the Blog area, or a write token. */
export type ArticleOrigin = "campaign" | "app" | "api";

/** Why a scheduled article lost its time without going out. */
export type UnscheduledReason = "by_hand" | "time_passed" | "campaign_rejected" | "blog_removed" | "empty";

export interface ArticleListItem {
  id: string;
  slug: string;
  title: string;
  status: ArticleStatus;
  /** Only a real date once `first_published_at` is set. */
  published_at: string;
  updated_at: string;
  /** Naive UTC; set only while a hidden article waits to go out. */
  scheduled_at: string | null;
  first_published_at: string | null;
  origin: ArticleOrigin;
  campaign_id: string | null;
  /** s28 thumbnail; null when the article has no featured image. */
  featured_image_url: string | null;
  featured_image_alt: string | null;
  /** The WordPress, WordPress.com or Webflow URL recorded for the article's Campaign, else null. */
  live_url: string | null;
  unscheduled_reason?: UnscheduledReason | null;
  /** The status of its Campaign; null without one. */
  campaign_status?: CampaignStatus | null;
}

export interface ArticleListResponse {
  items: ArticleListItem[];
  total: number;
}

export interface Article {
  id: string;
  client_id: string;
  campaign_id: string | null;
  slug: string;
  title: string;
  html: string;
  excerpt: string | null;
  meta_description: string | null;
  featured_image_url: string | null;
  featured_image_alt: string | null;
  author: string | null;
  tags: string[] | null;
  category: string | null;
  status: ArticleStatus;
  reading_time_minutes: number;
  /** Only a real date once `first_published_at` is set. */
  published_at: string;
  /** Naive UTC; set only while a hidden article waits to go out. */
  scheduled_at: string | null;
  /** Null until the first publication. */
  first_published_at: string | null;
  origin: ArticleOrigin;
  unscheduled_reason?: UnscheduledReason | null;
  /** The status of its Campaign, read together with the article; null without one. */
  campaign_status?: CampaignStatus | null;
  /** Changes with the text only, not with the status or the time. Sent back as `base_text_version`. */
  text_version?: TextVersion | null;
  created_at: string;
  updated_at: string;
}

/** Opaque: only compared by the server. */
export type TextVersion = string;

export interface RevisionListItem {
  revision_number: number;
  source: "initial" | "edit" | "restore";
  created_at: string;
}

export interface RevisionListResponse {
  items: RevisionListItem[];
}

export interface RevisionDetail {
  revision_number: number;
  title: string;
  html: string;
  excerpt: string | null;
  meta_description: string | null;
  tags: string[] | null;
  category: string | null;
  author: string | null;
  source: "initial" | "edit" | "restore";
  created_at: string;
}

export interface PublishHeadlessResponse {
  article_id: string;
  slug: string;
  status: string;
}
