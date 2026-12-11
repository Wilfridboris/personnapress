"use client";

import { isPublishJobOpen } from "@/lib/publishJob";
import { useState, useRef, useCallback, useEffect, useMemo, RefObject } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { GitBranch, Loader2, CheckCircle2, XCircle, RefreshCw, Check, AlertCircle } from "lucide-react";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import {
  NOT_READY_FALLBACK,
  SOCIAL_PLATFORMS,
  destinationFormat,
  destinationLabel,
  needsSentence,
  platformName,
  platformReadiness,
  postSectionId,
} from "@/lib/publishReadiness";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { useStickyFooter } from "@/hooks/useStickyFooter";
import { campaignsApi, clientsApi, jobsApi, publishingApi, fetchAPI, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Modal } from "@/components/ui/Modal";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { cn } from "@/lib/utils";
import { asUtcDate } from "@/lib/utcDate";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import type { Campaign, CampaignStatus, CampaignPostFormatState } from "@/lib/types";
import type { BlogEditorHandle } from "@/components/campaigns/BlogEditor";
import type { SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";
import { overLimit, HARD_LIMITS } from "@/lib/platformLimits";
import { campaignListTitle } from "@/lib/campaignTitle";

const GITHUB_SUPPORTED_FRAMEWORKS = ["jekyll", "plain_static", "astro", "nextjs", "hugo", "eleventy"];
const BLOG_ONLY_PLATFORMS = new Set(["wordpress", "wordpress-com", "webflow", "headless"]);

function platformLabel(platform: string): string {
  const MAP: Record<string, string> = {
    wordpress: "WordPress",
    "wordpress-com": "WordPress.com",
    webflow: "Webflow",
    x: "X",
    linkedin: "LinkedIn",
    github_pages: "GitHub Pages",
    instagram: "Instagram",
    facebook_page: "Facebook",
    threads: "Threads",
  };
  return MAP[platform] ?? platform;
}

/** A platform's name inside a sentence: "Publish to the Blog", "Publish to LinkedIn". */
function sentenceName(platform: string): string {
  return platform === "headless" ? "the Blog" : platformName(platform);
}

type GitHubResult =
  | { type: "pr"; prUrl: string; title: string }
  | { type: "commit"; commitSha: string; repoName: string };

function slugFromTitle(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9\s-]/g, "").replace(/\s+/g, "-").replace(/-+/g, "-").slice(0, 60).replace(/-$/, "") || "untitled";
}

function buildTargetFilePath(framework: string, publishPath: string, title: string): string {
  const slug = slugFromTitle(title);
  const today = new Date().toISOString().slice(0, 10);
  if (framework === "jekyll") return `_posts/${today}-${slug}.md`;
  if (framework === "plain_static") {
    const base = publishPath?.replace(/\/$/, "");
    return base ? `${base}/${slug}.html` : `${slug}.html`;
  }
  if (framework === "astro") return `src/content/blog/${slug}.md`;
  if (framework === "hugo") return `content/posts/${slug}.md`;
  if (framework === "eleventy") return `src/posts/${slug}.md`;
  if (framework === "nextjs") {
    const base = publishPath?.replace(/\/$/, "");
    return base ? `${base}/${slug}.md` : `posts/${slug}.md`;
  }
  return `${slug}.md`;
}

function extractMetaDescription(blogHtml: string | null): string {
  if (!blogHtml) return "";
  const match = blogHtml.match(/<!--\s*meta:\s*(.+?)\s*-->/i);
  return match ? match[1].trim() : "";
}

function buildFrontMatterPreview(
  framework: string,
  title: string,
  description: string,
  tags: string[],
  author?: string,
  categories?: string[],
): string {
  // Jekyll canonical date: "YYYY-MM-DD HH:MM:SS +0000"
  const nowIso = new Date().toISOString();
  const jekyllDate = nowIso.replace("T", " ").replace(/\.\d{3}Z$/, " +0000");
  const isoDate = nowIso.replace(/\.\d{3}Z$/, "Z"); // all other frameworks

  const safe = title.replace(/"/g, '\\"');
  const safeDesc = description.replace(/\r?\n/g, " ").replace(/"/g, '\\"');
  const tagsYaml = tags.length > 0
    ? `[${tags.map((t) => `"${t.replace(/\r?\n/g, " ").replace(/"/g, '\\"')}"`).join(", ")}]`
    : "";

  if (framework === "jekyll") {
    const catsLine = categories && categories.length > 0
      ? `\ncategories: [${categories.map((c) => c.replace(/"/g, '\\"')).join(", ")}]`
      : "";
    const tagsLine = tagsYaml ? `\ntags: ${tagsYaml}` : "";
    const authorLine = author ? `\nauthor: "${author.replace(/"/g, '\\"')}"` : "";
    return `---\nlayout: post\ntitle: "${safe}"\ndate: ${jekyllDate}\ndescription: "${safeDesc}"${catsLine}${tagsLine}${authorLine}\n---`;
  }
  if (framework === "astro") {
    const tagsLine = tagsYaml ? `\ntags: ${tagsYaml}` : "";
    return `---\ntitle: "${safe}"\ndescription: "${safeDesc}"\npubDate: "${isoDate}"\nheroImage: ""${tagsLine}\n---`;
  }
  if (framework === "hugo") {
    const catsLine = categories && categories.length > 0
      ? `\ncategories: [${categories.map((c) => c.replace(/"/g, '\\"')).join(", ")}]`
      : "";
    const tagsLine = tagsYaml ? `\ntags: ${tagsYaml}` : "";
    const authorLine = author ? `\nauthor: "${author.replace(/"/g, '\\"')}"` : "";
    return `---\ntitle: "${safe}"\ndate: ${isoDate}\ndescription: "${safeDesc}"\ndraft: false${tagsLine}${catsLine}${authorLine}\n---`;
  }
  const tagsLine = tagsYaml ? `\ntags: ${tagsYaml}` : "";
  return `---\ntitle: "${safe}"\ndate: ${isoDate}\ndescription: "${safeDesc}"${tagsLine}\n---`;
}

const PLATFORM_LABEL_MAP: Record<string, string> = {
  wordpress: "WordPress",
  "wordpress-com": "WordPress.com",
  webflow: "Webflow",
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  headless: "Blog",
};

/**
 * Why a chip cannot be toggled: its readiness is still loading ("checking"),
 * could not be loaded ("unknown"), or the platform already has this post
 * ("reached", republish only).
 */
type ChipBlock = "checking" | "unknown" | "reached";

const CHIP_BLOCK_TEXT: Record<ChipBlock, { short: string; spoken: string }> = {
  checking: { short: "Checking", spoken: "checking readiness" },
  unknown: { short: "Readiness not loaded", spoken: "readiness not loaded" },
  reached: { short: "Already published", spoken: "already published" },
};

function DestinationChip({
  platform,
  selected,
  onToggle,
  disabled,
  notReadyReason,
  block,
  format,
  label: labelOverride,
}: {
  platform: string;
  selected: boolean;
  onToggle: () => void;
  /** Temporarily locked (a publish is running); the chip keeps its look. */
  disabled?: boolean;
  /** Set when the backend would skip this platform: the chip cannot be toggled. */
  notReadyReason?: string;
  block?: ChipBlock;
  /** The format it will publish, for example "Reel"; omitted for a blog destination. */
  format?: string | null;
  label?: string;
}) {
  const label = labelOverride ?? PLATFORM_LABEL_MAP[platform] ?? platform;
  const notReady = !!notReadyReason;
  const locked = notReady || !!block;
  const name = format ? `${label} ${format}` : label;
  const ariaLabel = notReady
    ? `${name}, not ready: ${notReadyReason}`
    : block
    ? `${name}, ${CHIP_BLOCK_TEXT[block].spoken}`
    : undefined;
  return (
    <button
      type="button"
      // A locked chip stays focusable (aria-disabled) so a screen reader hears
      // why; it never toggles and is never selected.
      onClick={locked ? undefined : onToggle}
      disabled={!locked && disabled}
      aria-disabled={locked ? true : undefined}
      aria-pressed={locked ? false : selected}
      aria-busy={block === "checking" ? true : undefined}
      aria-label={ariaLabel}
      className={cn(
        "inline-flex items-center gap-1.5 px-3 py-1.5 max-md:min-h-[44px] text-sm border transition-colors duration-150",
        "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        notReady
          ? "bg-paper border-dashed border-graphite text-graphite cursor-not-allowed"
          : block
          ? "bg-paper border-border text-graphite cursor-not-allowed"
          : selected
          ? "bg-highlighter border-ink shadow-[2px_2px_0px_#111111] text-ink font-medium"
          : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
      )}
    >
      {notReady || block === "unknown" ? (
        <AlertCircle className="size-3" aria-hidden="true" />
      ) : block === "checking" ? (
        <Loader2 className="size-3 animate-spin" aria-hidden="true" />
      ) : block === "reached" ? (
        <CheckCircle2 className="size-3" aria-hidden="true" />
      ) : (
        selected && <Check className="size-3" aria-hidden="true" />
      )}
      <PlatformIcon platform={platform} className="size-3.5" color={selected && !locked ? "brand" : "mono"} aria-hidden="true" />
      {/* The spaces keep the accessible name readable ("Instagram Reel"). */}
      <span>{label}</span>
      {format && <>{" "}<span className="font-mono text-xs">{format}</span></>}
      {notReady && <>{" "}<span className="text-xs font-normal">{notReadyReason}</span></>}
      {!notReady && block && <>{" "}<span className="text-xs font-normal">{CHIP_BLOCK_TEXT[block].short}</span></>}
    </button>
  );
}

type PublishRowStatus = "publishing" | "published" | "already" | "skipped" | "failed";

interface PublishRow {
  platform: string;
  status: PublishRowStatus;
  reason?: string | null;
}

/** One sent platform's outcome, from its value in the publish job's `error_details`. */
function rowFromResult(platform: string, value: string | undefined): PublishRow {
  if (value === "success") return { platform, status: "published" };
  if (value === "already_published") return { platform, status: "already" };
  if (value === "success_text_only") {
    return { platform, status: "published", reason: "Image could not be attached" };
  }
  if (value === "skipped") return { platform, status: "skipped", reason: "Nothing to post for this format" };
  if (value === "already_publishing") {
    return { platform, status: "skipped", reason: "Another publish is still running" };
  }
  if (value === "over_limit") return { platform, status: "failed", reason: "Post text is over the limit" };
  if (value === undefined) return { platform, status: "failed", reason: "No result was reported" };
  const reason = value.length > 120 ? `${value.slice(0, 117)}...` : value;
  return { platform, status: "failed", reason };
}

/** The per-platform results of a publish job; only string values are kept. */
function parseJobResults(raw: string | null | undefined): Record<string, string> {
  try {
    const parsed: unknown = JSON.parse(raw ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>).filter(
        (entry): entry is [string, string] => typeof entry[1] === "string",
      ),
    );
  } catch {
    return {};
  }
}

/** Result values that mean the post is on that platform. */
const REACHED_RESULTS = new Set(["success", "success_text_only", "already_published"]);
/** Keys of a job result that are not platforms. */
const NON_PLATFORM_RESULT_KEYS = new Set(["general", "error"]);

const ROW_STATUS_TEXT: Record<PublishRowStatus, string> = {
  publishing: "Publishing",
  published: "Published",
  already: "Already published",
  skipped: "Skipped",
  failed: "Failed",
};

/** What a running video leg is doing now, for example "Uploading 40%". */
function activityText(leg: CampaignPostFormatState | undefined): string | null {
  const activity = leg?.publish_activity;
  if (!activity || !activity.in_flight) return null;
  if (activity.phase === "uploading") {
    return activity.percent != null ? `Uploading ${Math.round(activity.percent)}%` : "Uploading";
  }
  if (activity.phase === "processing") return "Processing";
  return null;
}

function getLocalDateTimeString(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function computePresets(): { label: string; value: string }[] {
  const now = new Date();
  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);

  const tomorrow9am = new Date(tomorrow);
  tomorrow9am.setHours(9, 0, 0, 0);

  const tomorrow1pm = new Date(tomorrow);
  tomorrow1pm.setHours(13, 0, 0, 0);

  // Next Saturday (if today is Saturday, next week's Saturday)
  const saturday = new Date(now);
  const dayOfWeek = saturday.getDay();
  const daysUntilSat = dayOfWeek === 6 ? 7 : (6 - dayOfWeek);
  saturday.setDate(saturday.getDate() + daysUntilSat);
  saturday.setHours(9, 0, 0, 0);

  // Next Monday — skip to the following Monday when today is Sunday (tomorrow IS Monday,
  // which would duplicate the "Tomorrow 9 AM" preset)
  const monday = new Date(now);
  const daysUntilMon = dayOfWeek === 1 ? 7 : dayOfWeek === 0 ? 8 : (1 - dayOfWeek + 7) % 7;
  monday.setDate(monday.getDate() + daysUntilMon);
  monday.setHours(9, 0, 0, 0);

  return [
    { label: "Tomorrow 9 AM", value: getLocalDateTimeString(tomorrow9am) },
    { label: "Tomorrow 1 PM", value: getLocalDateTimeString(tomorrow1pm) },
    { label: "This weekend", value: getLocalDateTimeString(saturday) },
    { label: "Next Monday 9 AM", value: getLocalDateTimeString(monday) },
  ];
}

function SchedulePicker({
  value,
  onChange,
  onConfirm,
  onCancel,
  confirmLabel,
  isSubmitting,
}: {
  value: string;
  onChange: (v: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
  confirmLabel: string;
  isSubmitting: boolean;
}) {
  const [showCustom, setShowCustom] = useState(false);
  const presets = useMemo(() => computePresets(), []);
  const userTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const isPastTime = Boolean(value && new Date(value) <= new Date());

  return (
    <div className="px-6 pt-3 pb-4 border-t border-border space-y-3">
      <div className="flex flex-wrap gap-2">
        {presets.map((p) => (
          <button
            key={p.label}
            type="button"
            onClick={() => { onChange(p.value); setShowCustom(false); }}
            className={cn(
              "px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
              "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
              value === p.value && !showCustom
                ? "bg-highlighter border-ink shadow-[2px_2px_0px_#111111] text-ink"
                : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
            )}
          >
            {p.label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setShowCustom(true)}
          className={cn(
            "px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            showCustom
              ? "bg-highlighter border-ink shadow-[2px_2px_0px_#111111] text-ink"
              : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
          )}
        >
          Custom
        </button>
      </div>
      {showCustom && (
        <div>
          <label
            htmlFor="schedule-datetime"
            className="block text-xs font-medium uppercase tracking-[0.06em] text-graphite mb-1"
          >
            Schedule date &amp; time
          </label>
          <input
            id="schedule-datetime"
            type="datetime-local"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm text-ink w-full"
          />
        </div>
      )}
      {value && !isPastTime && (
        <p className="text-xs font-medium text-ink">
          Will publish:{" "}
          {new Intl.DateTimeFormat(undefined, {
            weekday: "short",
            month: "short",
            day: "numeric",
            year: "numeric",
            hour: "numeric",
            minute: "2-digit",
            hour12: true,
            timeZoneName: "short",
          }).format(new Date(value))}
        </p>
      )}
      <p className="text-xs text-graphite">Schedules in {userTimezone}</p>
      {isPastTime && (
        <p className="text-xs text-danger" role="alert">
          Scheduled time must be in the future.
        </p>
      )}
      <div className="flex gap-3">
        <button
          type="button"
          onClick={onConfirm}
          disabled={!value || isPastTime || isSubmitting}
          className="px-5 py-2.5 bg-ink text-white text-sm font-medium disabled:opacity-50 disabled:cursor-not-allowed hover:bg-white hover:text-ink hover:border hover:border-ink transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none"
        >
          {isSubmitting ? (
            <span className="inline-block size-4 border-2 border-white border-t-transparent rounded-full animate-spin" aria-hidden="true" />
          ) : confirmLabel}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors rounded-none"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

interface ApprovalPanelProps {
  campaign: Campaign;
  blogEditorRef?: RefObject<BlogEditorHandle | null>;
  socialEditorsRef?: RefObject<SocialPostEditorsHandle | null>;
  onOptimisticStatus?: (status: CampaignStatus) => void;
  jobIsActive?: boolean;
  /** Platforms whose post section is on the page and editable now. */
  editablePostSections?: readonly string[];
  /** Shows a platform's post section (switching the mobile tab first). */
  onGoToPost?: (platform: string) => void;
}

export function ApprovalPanel({
  campaign,
  blogEditorRef,
  socialEditorsRef,
  onOptimisticStatus,
  jobIsActive = false,
  editablePostSections,
  onGoToPost,
}: ApprovalPanelProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  // FN-7: router.refresh() re-renders server data only; the post-formats state
  // (readiness verdict) and the media pool live in the TanStack Query cache.
  const invalidatePublishViews = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
    void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaign.id) });
  }, [queryClient, campaign.id]);
  const addToast = useUIStore((s) => s.addToast);
  const showUpgradePrompt = useUIStore((s) => s.showUpgradePrompt);
  // Whichever publish bar is on screen keeps the toasts above it.
  const stickyFooterRef = useStickyFooter();

  const [isApproving, setIsApproving] = useState(false);
  const [isRejecting, setIsRejecting] = useState(false);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [isPublishingHere, setIsPublishing] = useState(false);
  // A publish job still running (or cut off, until the server closes it):
  // publishing again now would post to every platform a second time.
  const publishJobOpen = isPublishJobOpen(campaign.publish_job);
  const isPublishing = isPublishingHere || publishJobOpen;
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [showRejectDialog, setShowRejectDialog] = useState(false);
  const [rejectionReason, setRejectionReason] = useState("");
  const [clientHasPlatforms, setClientHasPlatforms] = useState<boolean | null>(null);
  // A failed connections fetch is shown as such, never as "nothing connected".
  const [connectionsError, setConnectionsError] = useState(false);
  const [githubPublishReady, setGithubPublishReady] = useState(false);
  const [showSchedulePicker, setShowSchedulePicker] = useState(false);
  const [scheduledAt, setScheduledAt] = useState<string>("");
  const [isScheduling, setIsScheduling] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [showReschedulePicker, setShowReschedulePicker] = useState(false);
  const [rescheduleAt, setRescheduleAt] = useState<string>("");
  const [isRescheduling, setIsRescheduling] = useState(false);
  const [showRepublishControls, setShowRepublishControls] = useState(false);
  const [availablePlatforms, setAvailablePlatforms] = useState<string[]>([]);
  const [selectedPlatforms, setSelectedPlatforms] = useState<Set<string>>(new Set());
  const [platformLabels, setPlatformLabels] = useState<Record<string, string>>({});
  // One row per platform sent by the last Publish now on this page; replaces
  // the chips while it runs and after it ends, until dismissed.
  const [publishRows, setPublishRows] = useState<PublishRow[] | null>(null);

  const effectiveStatus = campaign.status;

  // Per-platform leg state (format, verdict, video activity): the chips use it
  // to judge each platform by the format it will actually publish.
  const footerNeedsLegs =
    effectiveStatus === "approved" ||
    effectiveStatus === "published" ||
    effectiveStatus === "partially_published";
  const postFormatsQuery = useCampaignPostFormats(campaign.id, footerNeedsLegs);
  const legs = postFormatsQuery.data?.posts ?? [];
  // A social platform is never judged by the Feed rules just because its legs
  // have not loaded. A failed refetch keeps the legs already loaded.
  const legsLoaded = postFormatsQuery.data !== undefined;
  const legsFailed = !legsLoaded && postFormatsQuery.isError;
  const legFor = (platform: string) => legs.find((l) => l.platform === platform);
  // Platforms removed from this Campaign (s20) are never offered, counted or
  // sent. The leg states follow an Add or Remove at once; until they load,
  // the Campaign's stored list stands in.
  const excludedPlatforms = new Set(
    legsLoaded
      ? legs.filter((l) => l.included === false).map((l) => l.platform)
      : (campaign.excluded_platforms ?? []),
  );
  const readinessOf = (platform: string) => platformReadiness(platform, legFor(platform), campaign);
  /** Chip and "needs" label: the account handle when known, else the platform name. */
  const labelOf = (platform: string) =>
    platformLabels[platform] ?? PLATFORM_LABEL_MAP[platform] ?? platformName(platform);

  // Results of the campaign's last publish job. When republishing, a platform
  // that already has the post is shown as such; on a partly published
  // campaign, one that was sent and did not get it belongs to the Retry panel.
  const lastJobResults = parseJobResults(campaign.publish_job?.error_details);
  const republishing = effectiveStatus === "published" || effectiveStatus === "partially_published";
  const reachedPlatforms: string[] = republishing
    ? Object.entries(lastJobResults)
        .filter(([, v]) => REACHED_RESULTS.has(v))
        .map(([k]) => k)
    : [];
  const retryPlatforms: string[] =
    effectiveStatus === "partially_published"
      ? Object.entries(lastJobResults)
          .filter(([k, v]) => !NON_PLATFORM_RESULT_KEYS.has(k) && !REACHED_RESULTS.has(v) && !excludedPlatforms.has(k))
          .map(([k]) => k)
      : [];
  const destinations = availablePlatforms.filter((p) => !retryPlatforms.includes(p) && !excludedPlatforms.has(p));
  const blockOf = (platform: string): ChipBlock | undefined => {
    if (reachedPlatforms.includes(platform)) return "reached";
    if (SOCIAL_PLATFORMS.has(platform) && !legsLoaded) return legsFailed ? "unknown" : "checking";
    return undefined;
  };
  const readyPlatforms = destinations.filter((p) => !blockOf(p) && readinessOf(p).ready);
  // Only ready chips are ever selected or sent.
  const selectedReady = readyPlatforms.filter((p) => selectedPlatforms.has(p));
  const notReadyPlatforms = destinations.filter((p) => !blockOf(p) && !readinessOf(p).ready);
  // Publish and Schedule wait until every social chip has been judged.
  const legsPending = !legsLoaded && destinations.some((p) => blockOf(p) === "checking" || blockOf(p) === "unknown");

  // Headless blog publish state
  const [headlessResult, setHeadlessResult] = useState<{ articleId: string; slug: string } | null>(
    campaign.article_id && campaign.article_slug
      ? { articleId: campaign.article_id, slug: campaign.article_slug }
      : null
  );

  // GitHub pre-publish panel state
  const [showGitHubPanel, setShowGitHubPanel] = useState(false);
  const [publishMode, setPublishMode] = useState<"pr" | "commit">("pr");
  const [showFrontMatter, setShowFrontMatter] = useState(false);
  const [activeGitHubJobId, setActiveGitHubJobId] = useState<string | null>(null);
  const [isGitHubPublishing, setIsGitHubPublishing] = useState(false);
  const [githubResult, setGithubResult] = useState<GitHubResult | null>(null);
  const [repoName, setRepoName] = useState<string | null>(null);
  const [directCommitDefault, setDirectCommitDefault] = useState(false);
  const [detectedFramework, setDetectedFramework] = useState<string>("");
  const [publishPath, setPublishPath] = useState<string>("");

  // Author & Categories optional frontmatter inputs (Jekyll / Hugo only)
  const [authorOverride, setAuthorOverride] = useState<string>("");
  const [categoriesInput, setCategoriesInput] = useState<string>("");
  const authorAutofilledRef = useRef(false);

  // Fetch client to pre-fill author
  const { data: clientData } = useQuery({
    queryKey: ["client", campaign.client_id],
    queryFn: () => clientsApi.get(campaign.client_id),
    staleTime: 60_000,
  });

  // One-time autofill from client name once loaded
  useEffect(() => {
    if (clientData?.name && !authorAutofilledRef.current) {
      setAuthorOverride(clientData.name);
      authorAutofilledRef.current = true;
    }
  }, [clientData?.name]);

  // Derived: parse comma-separated categories
  const parsedCategories = categoriesInput
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  const rejectBtnRef = useRef<HTMLButtonElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // The GitHub Pages file name comes from the shared Campaign title.
  const blogTitle = campaignListTitle(campaign);

  // Connections decide the destination chips (approved, published and
  // partly published footers share them).
  const showsPublishFooter =
    effectiveStatus === "approved" ||
    effectiveStatus === "published" ||
    effectiveStatus === "partially_published";
  useEffect(() => {
    if (showsPublishFooter && clientHasPlatforms === null && !connectionsError) {
      fetchAPI<{ items: Array<{ platform: string; connected: boolean; account_identifier?: string; github_detection?: { detected_framework: string; publish_path?: string } | null; direct_commit_default?: boolean }> }>(`/clients/${campaign.client_id}/connections`)
        .then((connections) => {
          const items = connections?.items ?? [];
          setClientHasPlatforms(items.length > 0);
          const ghConn = items.find((c) => c.platform === "github_pages" && c.connected);
          const framework = ghConn?.github_detection?.detected_framework ?? "";
          const ready = !!ghConn?.account_identifier && GITHUB_SUPPORTED_FRAMEWORKS.includes(framework);
          setGithubPublishReady(ready);
          if (ghConn) {
            setRepoName(ghConn.account_identifier ?? null);
            setDetectedFramework(framework);
            setPublishPath(ghConn.github_detection?.publish_path ?? "");
            const defaultCommit = ghConn.direct_commit_default ?? false;
            setDirectCommitDefault(defaultCommit);
            if (defaultCommit) setPublishMode("commit");
          }
          const igConn = items.find((c) => c.platform === "instagram" && c.connected);
          if (igConn?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, instagram: `@${igConn.account_identifier}` }));
          }
          const fbConn = items.find((c) => c.platform === "facebook_page" && c.connected);
          if (fbConn?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, facebook_page: fbConn.account_identifier! }));
          }
          const thConn = items.find((c) => c.platform === "threads" && c.connected);
          if (thConn?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, threads: `@${thConn.account_identifier}` }));
          }
          const connectedPlatforms = items
            .filter((c) => c.connected && c.platform !== "github_pages")
            .map((c) => c.platform)
            .filter((p) => campaign.campaign_type === "social_only" ? !BLOG_ONLY_PLATFORMS.has(p) : true);
          const allDestinations = campaign.campaign_type === "social_only"
            ? connectedPlatforms
            : [...connectedPlatforms, "headless"];
          setAvailablePlatforms(allDestinations);
          // Not-ready platforms are left out by `selectedReady`, which reads the
          // leg verdicts as they load, so a valid Reel is still preselected.
          setSelectedPlatforms(new Set(allDestinations));
        })
        .catch(() => {
          setGithubPublishReady(false);
          setConnectionsError(true);
        });
    }
  }, [showsPublishFooter, campaign.client_id, campaign.campaign_type, clientHasPlatforms, connectionsError]);

  // Where the last publish actually went, from the job results. Campaigns
  // published before results were kept show plain "Published".
  const publishedPlatforms = useMemo(
    () =>
      Object.entries(parseJobResults(campaign.publish_job?.error_details))
        .filter(([, v]) => REACHED_RESULTS.has(v))
        .map(([p]) => platformLabel(p)),
    [campaign.publish_job?.error_details],
  );

  // Reset selectedPlatforms to all-selected when republish panel opens
  useEffect(() => {
    if (showRepublishControls) {
      setSelectedPlatforms(new Set(availablePlatforms));
    }
  }, [showRepublishControls, availablePlatforms]);

  // The Dashboard and the Content list read ["campaigns"]: refresh them after
  // any status change made here.
  const invalidateCampaignViews = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["campaign", campaign.id] });
    void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
  }, [queryClient, campaign.id]);

  const handleApprove = useCallback(async () => {
    // Save unsaved format captions, alt text, Thread and Poll edits first (s21),
    // so what is approved is what is on screen. A refused save keeps its
    // messages at the fields and stops the approval.
    const editors = socialEditorsRef?.current;
    if (editors?.isDirty && editors.saveFormatEdits && !(await editors.saveFormatEdits())) {
      addToast("Some post edits were not saved. Fix the marked fields, then approve.", "error");
      return;
    }

    // Block approval if any leg fails pre-publish format validation (Story 27.8).
    // Read the cached post-formats query; the rules are derived by the backend
    // authority and consumed here, never re-derived in TypeScript. Publish is
    // the true hard gate, so this is a UX fast-fail, not the only guard.
    const postFormats = queryClient.getQueryData<{ posts: CampaignPostFormatState[] }>(
      postFormatsKey(campaign.id),
    );
    const formatMessages = (postFormats?.posts ?? [])
      .filter((leg) => leg.included !== false && leg.validation?.valid === false)
      .flatMap((leg) => leg.validation?.messages ?? []);
    if (formatMessages.length > 0) {
      addToast(formatMessages.join(" "), "error");
      return;
    }

    // Block approval if any non-empty post exceeds its platform hard limit.
    const socialValues = socialEditorsRef?.current?.getCurrentValues();

    // Map field names to platform_limits keys
    const socialPlatformMap: Array<[string, keyof typeof HARD_LIMITS, string]> = [
      ["x_post", "x", "X"],
      ["linkedin_post", "linkedin", "LinkedIn"],
      ["instagram_caption", "instagram", "Instagram"],
      ["facebook_post", "facebook_page", "Facebook"],
      ["threads_post", "threads", "Threads"],
    ];

    const overages: string[] = [];
    if (socialValues) {
      const removed = new Set(
        (postFormats?.posts ?? []).filter((leg) => leg.included === false).map((leg) => leg.platform),
      );
      for (const [field, platform, label] of socialPlatformMap) {
        if (removed.has(platform)) continue;
        const text = socialValues[field as keyof typeof socialValues] ?? "";
        if (text) {
          const overage = overLimit(platform, text);
          if (overage > 0) {
            overages.push(`${label} post is ${overage} character${overage === 1 ? "" : "s"} over the limit`);
          }
        }
      }
    }
    if (overages.length > 0) {
      addToast(overages.join(". ") + ".", "error");
      return;
    }

    const previousStatus = campaign.status;
    setIsApproving(true);
    onOptimisticStatus?.("approved");

    const isDirtyBlog = blogEditorRef?.current?.isDirty ?? false;
    const blogHtml = isDirtyBlog ? blogEditorRef?.current?.getCurrentHtml() : undefined;

    let editsPatched = false;
    try {
      if (blogHtml || socialValues) {
        await campaignsApi.patch(campaign.id, {
          ...(blogHtml ? { blog_html: blogHtml } : {}),
          ...(socialValues ?? {}),
        });
        editsPatched = true;
      }
      // The approved footer loads the connections itself once the status changes.
      await campaignsApi.approve(campaign.id);
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      if (editsPatched) router.refresh();
      addToast(err instanceof APIError ? err.message : "Approval failed.", "error");
    } finally {
      setIsApproving(false);
    }
  }, [campaign, blogEditorRef, socialEditorsRef, router, addToast, onOptimisticStatus, queryClient, invalidateCampaignViews]);

  const handleRejectConfirm = useCallback(async () => {
    const previousStatus = campaign.status;
    setIsRejecting(true);
    setShowRejectDialog(false);
    onOptimisticStatus?.("rejected");
    try {
      await campaignsApi.reject(campaign.id, rejectionReason || undefined);
      setRejectionReason("");
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      addToast(err instanceof APIError ? err.message : "Rejection failed.", "error");
    } finally {
      setIsRejecting(false);
    }
  }, [campaign, rejectionReason, router, addToast, onOptimisticStatus, invalidateCampaignViews]);

  const handleRegenerate = useCallback(async () => {
    setIsRegenerating(true);
    try {
      const result = await campaignsApi.regenerate(campaign.id);
      router.push(`/campaigns/${result.campaign_id}?job_id=${result.job_id}`);
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Regeneration failed.", "error");
      }
    } finally {
      setIsRegenerating(false);
    }
  }, [campaign.id, router, addToast, showUpgradePrompt]);

  // The connected platforms the running publish job was sent to (headless is
  // published inline), so its result rows list exactly what was sent.
  const sentPlatformsRef = useRef<string[]>([]);
  const sentHeadlessRef = useRef(false);

  // Plain functions: the React Compiler memoizes them (the readiness values
  // they read are derived on every render).
  const handlePublishNow = async () => {
    setIsPublishing(true);
    // Only ready chips are sent: the backend would skip the others.
    const connectedSelected = selectedReady.filter((p) => p !== "headless");
    const headlessSelected = selectedReady.includes("headless");
    sentPlatformsRef.current = connectedSelected;
    sentHeadlessRef.current = headlessSelected;
    setPublishRows([
      ...(headlessSelected ? [{ platform: "headless", status: "publishing" as const }] : []),
      ...connectedSelected.map((platform) => ({ platform, status: "publishing" as const })),
    ]);
    // Which step failed, so the rows keep what is true: a Headless Blog that
    // failed shows its reason, one already published stays published.
    let step: "headless" | "social" = "headless";
    try {
      if (headlessSelected) {
        const result = await campaignsApi.publishHeadless(campaign.id);
        setHeadlessResult({ articleId: result.article_id, slug: result.slug });
        setPublishRows((rows) =>
          (rows ?? []).map((r) => (r.platform === "headless" ? { ...r, status: "published" } : r)),
        );
      }
      step = "social";
      if (connectedSelected.length > 0) {
        const { job_id } = await campaignsApi.publishNow(campaign.id, connectedSelected);
        setActiveJobId(job_id);
        // Story 29.11 (29.3 deferral): refresh the leg states as the publish
        // starts, so the video status line and its polling begin at once.
        invalidatePublishViews();
      } else {
        setIsPublishing(false);
        if (headlessSelected) {
          addToast("Published to the Blog.", "success");
          router.refresh();
        }
      }
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Publish failed.", "error");
      }
      const reason = err instanceof APIError && err.message ? err.message : "Publish failed";
      const failedStep = step;
      setPublishRows((rows) => {
        const headlessRow = (rows ?? []).find((r) => r.platform === "headless");
        if (!headlessRow) return null;
        // The social posts were not sent; only the Headless Blog row stays.
        return [failedStep === "headless" ? { ...headlessRow, status: "failed", reason } : headlessRow];
      });
      setIsPublishing(false);
    }
  };

  const handleConfirmGitHubPublish = useCallback(async () => {
    setIsGitHubPublishing(true);
    try {
      const { job_id } = await publishingApi.publishGitHub(campaign.id, {
        mode: publishMode,
        author: authorOverride.trim() || undefined,
        categories: parsedCategories.length > 0 ? parsedCategories : undefined,
      });
      setActiveGitHubJobId(job_id);
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "GitHub publish failed.", "error");
      }
      setIsGitHubPublishing(false);
    }
  }, [campaign.id, publishMode, addToast, showUpgradePrompt]);

  const nothingSelected = selectedReady.length === 0;
  // Every platform was removed from the Campaign: nothing is left to publish.
  const noneIncluded = availablePlatforms.length > 0 && destinations.length === 0 && excludedPlatforms.size > 0;
  const noneIncludedReason = "Add at least one platform to publish this Campaign.";
  const noneIncludedId = `none-included-${campaign.id}`;
  // Not-ready (and already published) chips are not counted.
  const someNotReady = notReadyPlatforms.length > 0;
  const selectionCount = legsPending
    ? "Checking destinations"
    : `${selectedReady.length} of ${readyPlatforms.length} ${someNotReady ? "ready selected" : "selected"}`;
  // Every destination left is not ready: say so instead of "select one".
  const noneReady = !legsPending && readyPlatforms.length === 0 && someNotReady;
  const targetName =
    selectedReady.length === 1 ? sentenceName(selectedReady[0]) : `${selectedReady.length} platforms`;
  const publishButtonLabel = nothingSelected ? "Publish" : `Publish to ${targetName}`;
  // "Schedule the Blog" reads oddly: what is scheduled for the Blog is the article.
  const scheduleConfirmLabel = nothingSelected
    ? "Schedule"
    : selectedReady.length === 1 && selectedReady[0] === "headless"
      ? "Schedule the article"
      : `Schedule ${targetName}`;

  const handleConfirmSchedule = async () => {
    setIsScheduling(true);
    // Always the explicit list of ready platforms: an omitted list would run
    // every connected platform, including the ones the backend skips.
    const connectedSelected = selectedReady.filter((p) => p !== "headless");
    const headlessSelected = selectedReady.includes("headless");
    const settle = () => {
      setShowSchedulePicker(false);
      invalidateCampaignViews();
      router.refresh();
    };
    try {
      const isoAt = new Date(scheduledAt).toISOString();
      const when = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(scheduledAt));
      // Social first: the page shows that schedule, so a Headless Blog failure
      // after it still leaves the page consistent.
      if (connectedSelected.length > 0) {
        await campaignsApi.schedule(campaign.id, isoAt, connectedSelected);
        const what = connectedSelected.length === 1 ? platformName(connectedSelected[0]) : `${connectedSelected.length} platforms`;
        addToast(`Scheduled ${what} for ${when}.`, "success");
      }
      if (headlessSelected) {
        try {
          await campaignsApi.publishHeadless(campaign.id, isoAt);
          addToast(`Blog article scheduled for ${when}.`, "success");
        } catch (err) {
          if (connectedSelected.length === 0) throw err;
          addToast("Posts scheduled. The Blog article could not be scheduled.", "error");
        }
      }
      settle();
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Scheduling failed.", "error");
      }
    } finally {
      setIsScheduling(false);
    }
  };

  const handleCancelSchedule = useCallback(async () => {
    try {
      await campaignsApi.cancelSchedule(campaign.id);
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Could not cancel schedule.", "error");
    } finally {
      setIsCancelling(false);
    }
  }, [campaign.id, router, addToast, invalidateCampaignViews]);

  const handleConfirmReschedule = useCallback(async () => {
    setIsRescheduling(true);
    try {
      const isoAt = new Date(rescheduleAt).toISOString();
      // No platform list: the backend keeps the one stored with the schedule.
      await campaignsApi.reschedule(campaign.id, isoAt);
      setShowReschedulePicker(false);
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Rescheduling failed.", "error");
    } finally {
      setIsRescheduling(false);
    }
  }, [campaign.id, rescheduleAt, router, addToast, invalidateCampaignViews]);

  // Poll regular publish job every 2s while in-flight
  useEffect(() => {
    if (!activeJobId) return;
    let ticks = 0;
    const interval = setInterval(async () => {
      try {
        const job = await jobsApi.get(activeJobId);
        ticks += 1;
        // Story 29.11: while the job runs, refresh the leg states every 10 s,
        // so a video leg's status line (and its own polling) shows up as soon
        // as the worker reaches it, not only when the job ends.
        if (job.status !== "complete" && job.status !== "failed" && ticks % 5 === 0) {
          void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
        }
        if (job.status === "complete" || job.status === "failed") {
          clearInterval(interval);
          setIsPublishing(false);
          setActiveJobId(null);
          const jobResults = parseJobResults(job.error_details);
          // One row per sent platform: Published, Already published, Skipped
          // (with its reason) or Failed. A complete job with no results at all
          // (older backends) succeeded everywhere; a complete job that reported
          // other platforms but not this one had nothing new to post there.
          const hasResults = Object.keys(jobResults).length > 0;
          const resultRows = sentPlatformsRef.current.map((p): PublishRow => {
            if (p in jobResults || job.status !== "complete") return rowFromResult(p, jobResults[p]);
            return hasResults ? { platform: p, status: "already" } : { platform: p, status: "published" };
          });
          setPublishRows((rows) => [
            ...(rows ?? []).filter((r) => r.platform === "headless"),
            ...resultRows,
          ]);
          // FN-7: the readiness verdict and the media pool reflect the new state.
          invalidatePublishViews();
          if (job.status === "complete") {
            const skipped = resultRows
              .filter((r) => jobResults[r.platform] === "skipped")
              .map((r) => platformLabel(r.platform));
            // Newly published only: a Headless Blog published inline counts,
            // a platform that already had the post does not.
            const published = [
              ...(sentHeadlessRef.current ? ["headless"] : []),
              ...resultRows.filter((r) => r.status === "published").map((r) => r.platform),
            ];
            const allAlready =
              resultRows.length > 0 && resultRows.every((r) => r.status === "already");
            const baseMsg =
              published.length > 0
                ? `Published to ${published.length === 1 ? sentenceName(published[0]) : `${published.length} platforms`}.`
                : allAlready
                ? "Already published to all connected platforms."
                : skipped.length > 0
                ? ""
                : "Nothing was published.";
            const skippedMsg =
              skipped.length > 0 ? `${skipped.join(", ")} skipped: nothing to post for that format.` : "";
            addToast([baseMsg, skippedMsg].filter(Boolean).join(" "), "success");
            if (jobResults["x"] === "success_text_only") {
              addToast("X post published, image could not be attached.", "info");
            }
          } else {
            addToast(
              job.error_details
                ? "Some platforms failed to publish. Check the retry panel."
                : "Publish failed.",
              "error",
            );
          }
          // Stay on the Campaign: the footer now lists each platform's result.
          router.refresh();
        }
      } catch {
        // polling errors are transient — keep polling
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [activeJobId, router, addToast, invalidatePublishViews, queryClient, campaign.id]);

  // Poll GitHub publish job every 2s while in-flight
  useEffect(() => {
    if (!activeGitHubJobId) return;
    const interval = setInterval(async () => {
      try {
        const job = await jobsApi.get(activeGitHubJobId);
        if (job.status === "complete") {
          clearInterval(interval);
          setActiveGitHubJobId(null);
          setIsGitHubPublishing(false);
          setShowGitHubPanel(false);
          try {
            const details = job.error_details ? JSON.parse(job.error_details) : {};
            if (publishMode === "pr" && details.pr_url) {
              setGithubResult({ type: "pr", prUrl: details.pr_url, title: details.title ?? "" });
            } else if (publishMode === "commit" && details.commit_sha) {
              setGithubResult({ type: "commit", commitSha: details.commit_sha, repoName: details.repo_full_name ?? repoName ?? "" });
            }
          } catch {
            // parse error — just refresh
          }
          router.refresh();
        } else if (job.status === "failed") {
          clearInterval(interval);
          setActiveGitHubJobId(null);
          setIsGitHubPublishing(false);
          const details = (() => { try { return JSON.parse(job.error_details ?? "{}"); } catch { return {}; } })();
          addToast(details.message ?? "GitHub publish failed.", "error");
        }
      } catch {
        // polling errors are transient — keep polling
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [activeGitHubJobId, publishMode, repoName, router, addToast]);

  const togglePlatform = (platform: string) =>
    setSelectedPlatforms((prev) => {
      const next = new Set(prev);
      if (next.has(platform)) next.delete(platform);
      else next.add(platform);
      return next;
    });

  const hasSocialDestination = availablePlatforms.some((p) => SOCIAL_PLATFORMS.has(p));
  const connectionsHref = `/clients/${campaign.client_id}/connections`;

  /** "Go to X post", only when that post section is on the page and editable. */
  const renderGoToPost = (platform: string) =>
    onGoToPost && editablePostSections?.includes(platform) ? (
      <>
        {" "}
        <a
          href={`#${postSectionId(platform)}`}
          onClick={(e) => {
            e.preventDefault();
            onGoToPost(platform);
          }}
          className="text-ink underline underline-offset-2 hover:text-graphite focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
        >
          Go to {platformName(platform)} post
        </a>
      </>
    ) : null;

  /** "X needs post text." for a not-ready platform, with the chip's own label. */
  const needsLine = (platform: string) =>
    needsSentence(platform, readinessOf(platform).reason ?? NOT_READY_FALLBACK, labelOf(platform));

  const renderConnectionsError = () => (
    <p className="font-mono text-xs text-danger flex items-center gap-2 flex-wrap" role="alert">
      Couldn&apos;t load your connected accounts.
      <button
        type="button"
        onClick={() => setConnectionsError(false)}
        className="inline-flex items-center gap-1 text-ink underline underline-offset-2 hover:text-graphite focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
      >
        <RefreshCw className="size-3" aria-hidden="true" />
        Retry
      </button>
    </p>
  );

  /** One row per sent platform, during and after a Publish now. */
  const renderPublishRows = (rows: PublishRow[]) => (
    <div className="flex flex-col gap-2 w-full">
      <ul aria-label="Publish results" aria-live="polite" className="space-y-1.5">
        {rows.map((row) => {
          const leg = legFor(row.platform);
          const format = destinationFormat(row.platform, leg);
          const activity = row.status === "publishing" ? activityText(leg) : null;
          return (
            <li key={row.platform} className="flex items-center gap-2 text-sm text-ink flex-wrap">
              {row.status === "publishing" ? (
                <Loader2 className="size-4 animate-spin shrink-0" aria-hidden="true" />
              ) : row.status === "published" ? (
                <CheckCircle2 className="size-4 shrink-0 text-success" aria-hidden="true" />
              ) : row.status === "already" ? (
                <CheckCircle2 className="size-4 shrink-0 text-graphite" aria-hidden="true" />
              ) : row.status === "skipped" ? (
                <AlertCircle className="size-4 shrink-0 text-graphite" aria-hidden="true" />
              ) : (
                <XCircle className="size-4 shrink-0 text-danger" aria-hidden="true" />
              )}
              <PlatformIcon platform={row.platform} className="size-3.5" color="mono" aria-hidden="true" />
              <span className="font-medium">{platformName(row.platform)}</span>
              {format && <>{" "}<span className="font-mono text-xs text-graphite">{format}</span></>}
              {" "}
              <span className={cn("text-sm", row.status === "failed" ? "text-danger" : "text-graphite")}>
                {activity ?? ROW_STATUS_TEXT[row.status]}
                {row.reason ? `: ${row.reason}` : ""}
              </span>
            </li>
          );
        })}
      </ul>
      {isPublishing ? (
        <button
          type="button"
          disabled
          className="self-end inline-flex items-center gap-2 px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent opacity-50 cursor-not-allowed"
        >
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          Publishing...
        </button>
      ) : (
        <button
          type="button"
          onClick={() => setPublishRows(null)}
          className="self-start font-mono text-xs text-graphite underline underline-offset-2 hover:text-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
        >
          Back to publish options
        </button>
      )}
    </div>
  );

  /** Destination chips, the "needs" list and the action row (approved and republish footers). */
  const renderPublishControls = (mode: "approved" | "republish") => (
    <div className="flex flex-col gap-3 w-full">
      {connectionsError && renderConnectionsError()}
      {destinations.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {destinations.map((p) => {
            const block = blockOf(p);
            const readiness = block ? null : readinessOf(p);
            return (
              <DestinationChip
                key={p}
                platform={p}
                label={labelOf(p)}
                format={block === "checking" || block === "unknown" ? null : destinationFormat(p, legFor(p))}
                selected={!!readiness?.ready && selectedPlatforms.has(p)}
                onToggle={() => togglePlatform(p)}
                disabled={isPublishing || isGitHubPublishing}
                block={block}
                notReadyReason={readiness && !readiness.ready ? readiness.reason ?? NOT_READY_FALLBACK : undefined}
              />
            );
          })}
        </div>
      )}
      {legsFailed && (
        <p className="font-mono text-xs text-danger flex items-center gap-2 flex-wrap" role="alert">
          Couldn&apos;t check which posts are ready.
          <button
            type="button"
            onClick={() => void postFormatsQuery.refetch()}
            className="inline-flex items-center gap-1 text-ink underline underline-offset-2 hover:text-graphite focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            <RefreshCw className="size-3" aria-hidden="true" />
            Retry
          </button>
        </p>
      )}
      {noneIncluded && (
        <p id={noneIncludedId} className="font-mono text-xs text-danger">
          {noneIncludedReason}
        </p>
      )}
      {noneReady && (
        <p className="font-mono text-xs text-danger" role="alert">
          No destination is ready yet. Fix the items below.
        </p>
      )}
      {notReadyPlatforms.length > 0 && (
        <ul aria-label="Not ready to publish" className="space-y-1">
          {notReadyPlatforms.map((p) => (
            <li key={p} className="font-mono text-xs text-graphite">
              {needsLine(p)}
              {renderGoToPost(p)}
            </li>
          ))}
        </ul>
      )}
      {!hasSocialDestination && availablePlatforms.includes("headless") && (
        <p className="font-mono text-xs text-graphite">
          No social accounts connected yet.{" "}
          <Link href={connectionsHref} className="text-ink underline underline-offset-2 hover:text-graphite">
            Connect a platform
          </Link>
        </p>
      )}
      {nothingSelected && !noneReady && !legsPending && readyPlatforms.length > 0 && (
        <p className="font-mono text-xs text-danger" role="alert">
          Select at least one destination to publish.
        </p>
      )}
      {/* Action row */}
      <div className="flex items-center gap-3 flex-wrap">
        <p className="font-mono text-xs text-graphite mr-auto" aria-live="polite">
          {selectionCount}
        </p>
        {githubPublishReady && (
          <button
            type="button"
            onClick={() => {
              if (mode === "republish") setGithubResult(null);
              setShowGitHubPanel((v) => !v);
            }}
            disabled={mode === "approved" && (isPublishing || isGitHubPublishing)}
            className={cn(
              "inline-flex items-center gap-2 px-5 py-2.5 border border-ink text-ink text-sm font-medium",
              "hover:bg-ink hover:text-white transition-colors",
              "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none",
              "disabled:opacity-50 disabled:cursor-not-allowed",
            )}
          >
            <GitBranch className="size-4" aria-hidden="true" />
            Publish to GitHub
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            if (noneIncluded) return;
            if (mode === "republish") setScheduledAt("");
            setShowSchedulePicker((v) => !v);
          }}
          disabled={!noneIncluded && (nothingSelected || legsPending || publishJobOpen)}
          aria-disabled={noneIncluded || undefined}
          aria-describedby={noneIncluded ? noneIncludedId : undefined}
          className="inline-flex items-center px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none disabled:opacity-50 disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:cursor-not-allowed"
        >
          Schedule
        </button>
        <button
          type="button"
          onClick={() => {
            if (!noneIncluded) void handlePublishNow();
          }}
          disabled={!noneIncluded && (isPublishing || isGitHubPublishing || nothingSelected || legsPending)}
          aria-disabled={noneIncluded || undefined}
          aria-describedby={noneIncluded ? noneIncludedId : undefined}
          className={cn(
            "inline-flex items-center gap-2 px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent",
            "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none",
            "aria-disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:shadow-none",
          )}
        >
          {isPublishing ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
          {isPublishing ? "Publishing..." : publishButtonLabel}
        </button>
      </div>
      {headlessResult && (
        <Link
          href={`/articles/${headlessResult.articleId}`}
          className="font-mono text-xs text-graphite underline hover:text-ink"
        >
          View in Blog ({headlessResult.slug})
        </Link>
      )}
    </div>
  );

  // Post-approved state
  if (effectiveStatus === "approved") {
    const isScheduled = campaign.scheduled_at != null;

    if (isScheduled) {
      // [] means every connected platform; null means the list is not known
      // (the date is shown alone).
      const scheduledList = campaign.scheduled_platforms;
      const scheduledLine =
        scheduledList == null
          ? null
          : scheduledList.length === 0
          ? "All connected platforms"
          : scheduledList.map((p) => destinationLabel(p, legFor(p))).join(", ");
      // A stored platform that is no longer ready is skipped at run time.
      const scheduledTargets = (
        scheduledList == null ? [] : scheduledList.length === 0 ? availablePlatforms : scheduledList
      ).filter((p) => !excludedPlatforms.has(p));
      const scheduledNeeds = legsLoaded
        ? scheduledTargets.filter((p) => SOCIAL_PLATFORMS.has(p) && !readinessOf(p).ready)
        : [];
      return (
        <div ref={stickyFooterRef} className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
          <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
            <div className="flex flex-col gap-1">
              <p className="text-sm text-graphite">
                <span className="font-medium text-ink">Scheduled for</span>
                {" "}
                <span>
                  {new Intl.DateTimeFormat(undefined, {
                    weekday: "long",
                    month: "long",
                    day: "numeric",
                    year: "numeric",
                    hour: "numeric",
                    minute: "2-digit",
                    timeZoneName: "short",
                  }).format(asUtcDate(campaign.scheduled_at!))}
                </span>
              </p>
              {scheduledLine && (
                <p className="font-mono text-xs text-graphite" data-scheduled-platforms="">
                  {scheduledLine}
                </p>
              )}
              {scheduledNeeds.length > 0 && (
                <ul aria-label="Not ready to publish" className="space-y-1">
                  {scheduledNeeds.map((p) => (
                    <li key={p} className="font-mono text-xs text-danger">
                      {needsLine(p)} It will be skipped unless fixed.
                      {renderGoToPost(p)}
                    </li>
                  ))}
                </ul>
              )}
              <Link
                href="/calendar"
                className="self-start font-mono text-xs text-graphite underline underline-offset-2 hover:text-ink"
              >
                View in calendar
              </Link>
            </div>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => {
                  const willOpen = !showReschedulePicker;
                  setShowReschedulePicker((v) => !v);
                  if (willOpen) {
                    setRescheduleAt(getLocalDateTimeString(asUtcDate(campaign.scheduled_at!)));
                  }
                }}
                className="inline-flex items-center px-4 py-2 text-sm font-mono border border-ink bg-paper text-ink shadow-[2px_2px_0px_#111111] hover:bg-ink hover:text-paper transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 min-h-[44px]"
              >
                Reschedule
              </button>
              <button
                type="button"
                onClick={handleCancelSchedule}
                disabled={isCancelling}
                className="text-sm text-graphite underline hover:text-ink disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {isCancelling ? "Cancelling..." : "Cancel schedule"}
              </button>
            </div>
          </div>
          {showReschedulePicker && (
            <SchedulePicker
              value={rescheduleAt}
              onChange={setRescheduleAt}
              onConfirm={handleConfirmReschedule}
              onCancel={() => setShowReschedulePicker(false)}
              confirmLabel="Confirm reschedule"
              isSubmitting={isRescheduling}
            />
          )}
        </div>
      );
    }

    const targetFilePath = buildTargetFilePath(detectedFramework, publishPath, blogTitle);
    const metaDescription = extractMetaDescription(campaign.blog_html);
    const frontMatterTags = campaign.voice_score?.tags ?? [];
    const frontMatterPreview = buildFrontMatterPreview(
      detectedFramework,
      blogTitle,
      metaDescription,
      frontMatterTags,
      authorOverride.trim() || undefined,
      parsedCategories.length > 0 ? parsedCategories : undefined,
    );
    const hasPrOpen = !!campaign.github_pr_url && !githubResult;
    const prDisplayUrl = githubResult?.type === "pr" ? githubResult.prUrl : campaign.github_pr_url ?? "";

    return (
      <div ref={stickyFooterRef} className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
        {/* Main action row */}
        <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-3">
            <p className="font-mono text-xs text-graphite uppercase tracking-wider">
              Campaign approved
            </p>
            {hasPrOpen && <PullRequestLink href={prDisplayUrl} />}
          </div>
          {publishRows ? (
            renderPublishRows(publishRows)
          ) : connectionsError ? (
            renderConnectionsError()
          ) : clientHasPlatforms === null ? (
            <SkeletonGroup label="publish options" className="flex items-center gap-2">
              <Skeleton className="h-8 w-24" />
              <Skeleton className="h-8 w-20" />
            </SkeletonGroup>
          ) : availablePlatforms.length === 0 ? (
            <div className="flex items-center gap-4 flex-wrap">
              <p className="text-sm text-ink">Connect a platform to publish. Your campaign is approved and ready.</p>
              <Link
                href={connectionsHref}
                className="inline-flex items-center px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                Connect a platform
              </Link>
            </div>
          ) : (
            renderPublishControls("approved")
          )}
        </div>

        {/* Schedule picker */}
        {showSchedulePicker && (
          <SchedulePicker
            value={scheduledAt}
            onChange={setScheduledAt}
            onConfirm={handleConfirmSchedule}
            onCancel={() => setShowSchedulePicker(false)}
            confirmLabel={scheduleConfirmLabel}
            isSubmitting={isScheduling}
          />
        )}

        {/* GitHub pre-publish confirmation panel */}
        {showGitHubPanel && !githubResult && (
          <div className="border-t border-[#E5E5E5] bg-[#F9F9F6] px-6 py-6 space-y-4">
            {/* Target info */}
            <div className="space-y-1">
              <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">Publishing to</p>
              <p className="text-sm font-medium text-ink">{repoName ?? "GitHub"}</p>
            </div>
            <div className="space-y-1">
              <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">File</p>
              <p
                className="font-mono text-[13px] text-ink"
                role="region"
                aria-label="Publish target file path"
              >
                {targetFilePath}
              </p>
            </div>

            {/* Author & Categories — Jekyll and Hugo only */}
            {(detectedFramework === "jekyll" || detectedFramework === "hugo") && (
              <div className="grid grid-cols-2 gap-x-6 gap-y-4">

                {/* Author */}
                <div className="space-y-1.5">
                  <label
                    htmlFor="gh-fm-author"
                    className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]"
                  >
                    Author
                    <span className="ml-1 normal-case font-normal text-[#999999]">optional</span>
                  </label>
                  <input
                    id="gh-fm-author"
                    type="text"
                    value={authorOverride}
                    onChange={(e) => setAuthorOverride(e.target.value)}
                    placeholder="e.g. Jane Smith"
                    aria-label="Post author written to frontmatter author field"
                    className={cn(
                      "w-full bg-transparent px-0 py-1.5",
                      "border-0 border-b border-[#E5E5E5] text-sm text-[#111111]",
                      "placeholder:text-[#BBBBBB]",
                      "outline-none focus:border-b-2 focus:border-[#111111]",
                      "transition-[border-color,border-width] duration-150",
                    )}
                  />
                </div>

                {/* Categories */}
                <div className="space-y-1.5">
                  <label
                    htmlFor="gh-fm-categories"
                    className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]"
                  >
                    Categories
                    <span className="ml-1 normal-case font-normal text-[#999999]">optional</span>
                  </label>
                  <input
                    id="gh-fm-categories"
                    type="text"
                    value={categoriesInput}
                    onChange={(e) => setCategoriesInput(e.target.value)}
                    placeholder="guides, facebook"
                    aria-label="Post categories for frontmatter, comma-separated slugs"
                    className={cn(
                      "w-full bg-transparent px-0 py-1.5",
                      "border-0 border-b border-[#E5E5E5] text-sm text-[#111111]",
                      "placeholder:text-[#BBBBBB]",
                      "outline-none focus:border-b-2 focus:border-[#111111]",
                      "transition-[border-color,border-width] duration-150",
                    )}
                  />
                  <p className="text-[11px] text-[#999999]">Comma-separated slugs</p>
                </div>

              </div>
            )}

            {/* Front matter toggle */}
            <div>
              <button
                type="button"
                aria-expanded={showFrontMatter}
                onClick={() => setShowFrontMatter((v) => !v)}
                className="text-sm text-graphite hover:text-ink underline underline-offset-2 focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                {showFrontMatter ? "Hide front matter" : "Show front matter"}
              </button>
              {showFrontMatter && (
                <pre
                  role="region"
                  aria-label="Publish target file path"
                  className="mt-2 font-mono text-[12px] bg-[#F9F9F6] border border-[#E5E5E5] p-3 overflow-x-auto text-ink"
                >
                  {frontMatterPreview}
                </pre>
              )}
            </div>

            {/* Mode selector */}
            <div
              role="radiogroup"
              aria-label="Publish mode"
              className="flex gap-3"
            >
              {(["pr", "commit"] as const).map((mode) => {
                const isSelected = publishMode === mode;
                return (
                  <button
                    key={mode}
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    onClick={() => setPublishMode(mode)}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setPublishMode(mode); } }}
                    className={cn(
                      "flex-1 text-left p-3 border transition-all focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                      isSelected
                        ? "bg-[#FFF1B8] border-[#111111] shadow-[4px_4px_0px_#111111]"
                        : "bg-white border-[#E5E5E5]"
                    )}
                  >
                    <p className="text-sm font-medium text-ink">
                      {mode === "pr" ? "Open Pull Request" : "Commit directly"}
                    </p>
                    <p className="text-[12px] text-graphite mt-0.5">
                      {mode === "pr"
                        ? "Creates a PR for review before going live"
                        : "Commits straight to the default branch"}
                    </p>
                  </button>
                );
              })}
            </div>

            {/* Actions */}
            <div className="flex items-center gap-4">
              <button
                type="button"
                onClick={handleConfirmGitHubPublish}
                disabled={isGitHubPublishing}
                className={cn(
                  "inline-flex items-center gap-2 px-5 py-2.5 bg-[#111111] text-white text-sm font-medium",
                  "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-[#111111] hover:border hover:border-[#111111] transition-all",
                  "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 rounded-none",
                  "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none",
                )}
              >
                {isGitHubPublishing && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
                {isGitHubPublishing ? "Publishing..." : "Confirm and publish"}
              </button>
              <button
                type="button"
                onClick={() => setShowGitHubPanel(false)}
                className="text-sm text-[#555555] hover:text-[#111111] underline focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* PR result state */}
        {(githubResult?.type === "pr" || hasPrOpen) && prDisplayUrl && (
          <div className="border-t border-[#E5E5E5] px-6 py-3">
            <p className="text-sm text-ink">
              PR opened{" "}
              <a
                href={prDisplayUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-ink underline hover:text-graphite"
              >
                {githubResult?.type === "pr"
                  ? (githubResult.title.length > 45 ? githubResult.title.slice(0, 45) + "…" : githubResult.title)
                  : "View PR"}
              </a>
            </p>
          </div>
        )}

        {/* Commit result state */}
        {githubResult?.type === "commit" && (
          <div className="border-t border-[#E5E5E5] px-6 py-3">
            <p className="text-sm text-ink">
              {"Published to "}
              {githubResult.repoName}
              {" "}
              <a
                href={`https://github.com/${githubResult.repoName}/commit/${githubResult.commitSha}`}
                target="_blank"
                rel="noopener noreferrer"
                className="font-mono text-xs text-ink underline hover:text-graphite"
              >
                {githubResult.commitSha.slice(0, 7)}
              </a>
            </p>
          </div>
        )}
      </div>
    );
  }

  // Published (and partly published) state
  if (effectiveStatus === "published" || effectiveStatus === "partially_published") {
    const basePublishedLine = publishedPlatforms.length > 0
      ? `Published to ${publishedPlatforms.join(", ")}`
      : "Published";
    // Partly published: name what did not get the post; the Retry panel
    // above resends it, so "Publish to more platforms" leaves those out.
    const failedNames = retryPlatforms.map((p) => platformLabel(p));
    const publishedLine =
      effectiveStatus === "partially_published" && failedNames.length > 0
        ? `${basePublishedLine}. Failed: ${failedNames.join(", ")}. Use Retry above to resend ${failedNames.length === 1 ? "it" : "them"}.`
        : basePublishedLine;

    const targetFilePath = buildTargetFilePath(detectedFramework, publishPath, blogTitle);
    const metaDescription = extractMetaDescription(campaign.blog_html);
    const frontMatterTags = campaign.voice_score?.tags ?? [];
    const frontMatterPreview = buildFrontMatterPreview(
      detectedFramework,
      blogTitle,
      metaDescription,
      frontMatterTags,
      authorOverride.trim() || undefined,
      parsedCategories.length > 0 ? parsedCategories : undefined,
    );

    return (
      <div ref={stickyFooterRef} className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
        <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
          <p className="text-sm text-graphite">
            <span className="font-medium text-ink">{publishedLine}</span>
            {" "}
            <span>
              {new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(
                new Date(campaign.updated_at),
              )}
            </span>
          </p>
          <button
            type="button"
            onClick={() => setShowRepublishControls((v) => !v)}
            className="font-mono text-xs text-graphite underline underline-offset-2 hover:text-ink transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            {showRepublishControls ? "Hide publish options" : "Publish to more platforms"}
          </button>
        </div>

        {publishRows && <div className="px-6 pb-4">{renderPublishRows(publishRows)}</div>}

        {showRepublishControls && !publishRows && (
          <div className="px-6 pb-4 pt-0 border-t border-border">
            <p className="font-mono text-xs text-graphite uppercase tracking-wider mb-3 pt-3">
              Publish to additional platforms
            </p>
            {renderPublishControls("republish")}

            {showGitHubPanel && !githubResult && (
              <div className="mt-4 border-t border-[#E5E5E5] bg-[#F9F9F6] px-0 py-6 space-y-4">
                <div className="space-y-1">
                  <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">Publishing to</p>
                  <p className="text-sm font-medium text-ink">{repoName ?? "GitHub"}</p>
                </div>
                <div className="space-y-1">
                  <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">File</p>
                  <p className="font-mono text-[13px] text-ink" role="region" aria-label="Publish target file path">
                    {targetFilePath}
                  </p>
                </div>

                {/* Author & Categories — Jekyll and Hugo only */}
                {(detectedFramework === "jekyll" || detectedFramework === "hugo") && (
                  <div className="grid grid-cols-2 gap-x-6 gap-y-4">

                    {/* Author */}
                    <div className="space-y-1.5">
                      <label
                        htmlFor="gh-fm-author-republish"
                        className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]"
                      >
                        Author
                        <span className="ml-1 normal-case font-normal text-[#999999]">optional</span>
                      </label>
                      <input
                        id="gh-fm-author-republish"
                        type="text"
                        value={authorOverride}
                        onChange={(e) => setAuthorOverride(e.target.value)}
                        placeholder="e.g. Jane Smith"
                        aria-label="Post author written to frontmatter author field"
                        className={cn(
                          "w-full bg-transparent px-0 py-1.5",
                          "border-0 border-b border-[#E5E5E5] text-sm text-[#111111]",
                          "placeholder:text-[#BBBBBB]",
                          "outline-none focus:border-b-2 focus:border-[#111111]",
                          "transition-[border-color,border-width] duration-150",
                        )}
                      />
                    </div>

                    {/* Categories */}
                    <div className="space-y-1.5">
                      <label
                        htmlFor="gh-fm-categories-republish"
                        className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]"
                      >
                        Categories
                        <span className="ml-1 normal-case font-normal text-[#999999]">optional</span>
                      </label>
                      <input
                        id="gh-fm-categories-republish"
                        type="text"
                        value={categoriesInput}
                        onChange={(e) => setCategoriesInput(e.target.value)}
                        placeholder="guides, facebook"
                        aria-label="Post categories for frontmatter, comma-separated slugs"
                        className={cn(
                          "w-full bg-transparent px-0 py-1.5",
                          "border-0 border-b border-[#E5E5E5] text-sm text-[#111111]",
                          "placeholder:text-[#BBBBBB]",
                          "outline-none focus:border-b-2 focus:border-[#111111]",
                          "transition-[border-color,border-width] duration-150",
                        )}
                      />
                      <p className="text-[11px] text-[#999999]">Comma-separated slugs</p>
                    </div>

                  </div>
                )}

                <button
                  type="button"
                  aria-expanded={showFrontMatter}
                  onClick={() => setShowFrontMatter((v) => !v)}
                  className="text-sm text-graphite hover:text-ink underline underline-offset-2 focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                >
                  {showFrontMatter ? "Hide front matter" : "Show front matter"}
                </button>
                {showFrontMatter && (
                  <pre className="mt-2 font-mono text-[12px] bg-[#F9F9F6] border border-[#E5E5E5] p-3 overflow-x-auto text-ink">
                    {frontMatterPreview}
                  </pre>
                )}
                <div role="radiogroup" aria-label="Publish mode" className="flex gap-3">
                  {(["pr", "commit"] as const).map((mode) => {
                    const isSelected = publishMode === mode;
                    return (
                      <button
                        key={mode}
                        type="button"
                        role="radio"
                        aria-checked={isSelected}
                        onClick={() => setPublishMode(mode)}
                        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setPublishMode(mode); } }}
                        className={cn(
                          "flex-1 text-left p-3 border transition-all focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                          isSelected ? "bg-[#FFF1B8] border-[#111111] shadow-[4px_4px_0px_#111111]" : "bg-white border-[#E5E5E5]"
                        )}
                      >
                        <p className="text-sm font-medium text-ink">
                          {mode === "pr" ? "Open Pull Request" : "Commit directly"}
                        </p>
                        <p className="text-[12px] text-graphite mt-0.5">
                          {mode === "pr" ? "Creates a PR for review before going live" : "Commits straight to the default branch"}
                        </p>
                      </button>
                    );
                  })}
                </div>
                <div className="flex items-center gap-4">
                  <button
                    type="button"
                    onClick={handleConfirmGitHubPublish}
                    disabled={isGitHubPublishing}
                    className={cn(
                      "inline-flex items-center gap-2 px-5 py-2.5 bg-[#111111] text-white text-sm font-medium",
                      "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-[#111111] hover:border hover:border-[#111111] transition-all",
                      "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 rounded-none",
                      "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none",
                    )}
                  >
                    {isGitHubPublishing && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
                    {isGitHubPublishing ? "Publishing..." : "Confirm and publish"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowGitHubPanel(false)}
                    className="text-sm text-[#555555] hover:text-[#111111] underline focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {showSchedulePicker && (
              <div className="mt-4">
                <SchedulePicker
                  value={scheduledAt}
                  onChange={setScheduledAt}
                  onConfirm={handleConfirmSchedule}
                  onCancel={() => setShowSchedulePicker(false)}
                  confirmLabel={scheduleConfirmLabel}
                  isSubmitting={isScheduling}
                />
              </div>
            )}
          </div>
        )}
      </div>
    );
  }

  // Post-rejected state
  if (effectiveStatus === "rejected") {
    return (
      <div ref={stickyFooterRef} className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border px-6 py-4 pb-[calc(1rem+env(safe-area-inset-bottom))] flex items-center justify-between gap-3 flex-wrap">
        <p className="font-mono text-xs text-danger uppercase tracking-wider">
          Campaign rejected{campaign.rejection_reason ? `. ${campaign.rejection_reason}` : ""}
        </p>
        <button
          type="button"
          onClick={handleRegenerate}
          disabled={isRegenerating}
          className={cn(
            "inline-flex items-center gap-2 px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent",
            "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none"
          )}
        >
          {isRegenerating ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : <RefreshCw className="size-4" aria-hidden="true" />}
          Rewrite from the same notes
        </button>
      </div>
    );
  }

  // Failed state — RetryPanel handles the UI; sticky footer is empty
  if (effectiveStatus === "failed") {
    return null;
  }

  // Pending approval state
  return (
    <>
      <div ref={stickyFooterRef} className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border px-6 py-4 flex items-center justify-end gap-3 max-md:p-4 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))] max-md:gap-3 max-md:z-40 max-md:border-[#111111] max-md:bg-[#FFFFFF]">
        <button
          ref={rejectBtnRef}
          type="button"
          onClick={() => setShowRejectDialog(true)}
          disabled={isApproving || isRejecting || jobIsActive}
          aria-label="Reject campaign"
          className={cn(
            "inline-flex items-center gap-2 rounded-none px-5 py-2.5 border border-ink text-ink text-sm font-medium max-md:flex-1 max-md:min-h-[44px] max-md:justify-center",
            "hover:bg-ink hover:text-white transition-colors",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            "disabled:opacity-40 disabled:cursor-not-allowed"
          )}
        >
          {isRejecting ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : <XCircle className="size-4" aria-hidden="true" />}
          Reject
        </button>
        <button
          type="button"
          onClick={handleApprove}
          disabled={isApproving || isRejecting || jobIsActive}
          aria-label="Approve campaign"
          className={cn(
            "inline-flex items-center gap-2 rounded-none px-5 py-2.5 bg-ink text-white text-sm font-medium border border-transparent max-md:flex-1 max-md:min-h-[44px] max-md:justify-center",
            "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            "disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none"
          )}
        >
          {isApproving ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : <CheckCircle2 className="size-4" aria-hidden="true" />}
          Approve
        </button>
      </div>

      <Modal
        isOpen={showRejectDialog}
        onClose={() => {
          setShowRejectDialog(false);
          setRejectionReason("");
        }}
        title="Reject this campaign?"
        titleId="reject-dialog-heading"
        triggerRef={rejectBtnRef}
        initialFocusRef={textareaRef}
      >
        <textarea
          ref={textareaRef}
          placeholder="Reason (optional). This helps us improve future generations"
          rows={3}
          className="w-full border-b border-ink focus:border-b-2 focus:outline-none bg-transparent text-sm font-mono text-ink resize-none px-0 py-2 mt-4"
          value={rejectionReason}
          onChange={(e) => setRejectionReason(e.target.value)}
        />
        <div data-modal-actions className="flex items-center justify-end gap-3 mt-6">
          <button
            type="button"
            onClick={() => {
              setShowRejectDialog(false);
              setRejectionReason("");
            }}
            className="px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-paper transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleRejectConfirm}
            className="px-5 py-2.5 bg-danger text-white text-sm font-medium hover:bg-danger/90 transition-colors focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-2"
          >
            Reject campaign
          </button>
        </div>
      </Modal>
    </>
  );
}
