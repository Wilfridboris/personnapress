"use client";

import { isPublishJobOpen } from "@/lib/publishJob";
import { useState, useRef, useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { GitBranch, CheckCircle2, XCircle, RefreshCw } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { usePostMediaLookup } from "@/hooks/usePostMediaLookup";
import {
  SOCIAL_PLATFORMS,
  destinationFormat,
  destinationLabel,
  platformName,
} from "@/lib/publishReadiness";
import { readyLine, type ReadyLine } from "@/lib/readyLine";
import { useSaveTracker } from "@/lib/saveTracker";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { campaignsApi, clientsApi, jobsApi, publishingApi, fetchAPI, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { usePlanBlockedReason } from "@/hooks/useSubscription";
import { isPlanBlockedError } from "@/lib/plans/blocked";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { PublishBar, type PublishChipData, type PublishChipState } from "@/components/campaigns/PublishBar";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { SchedulePicker } from "@/components/campaigns/SchedulePicker";
import { ViewLiveLink } from "@/components/campaigns/ViewLiveLink";
import { retryAttemptText, retryOffered } from "@/components/campaigns/PostFailureAlert";
import { OUTCOME_UNKNOWN, usePublishRetry } from "@/hooks/usePublishRetry";
import { cn } from "@/lib/utils";
import { asUtcDate } from "@/lib/utcDate";
import { formatScheduledDetail } from "@/lib/status";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import type { Campaign, CampaignStatus, CampaignPostFormatState } from "@/lib/types";
import { campaignListTitle } from "@/lib/campaignTitle";
import { connectionsHref } from "@/lib/oauthState";

const GITHUB_SUPPORTED_FRAMEWORKS = ["jekyll", "plain_static", "astro", "nextjs", "hugo", "eleventy"];
const BLOG_ONLY_PLATFORMS = new Set(["wordpress", "wordpress-com", "webflow", "headless"]);
/** Blog destinations with no card: a failed one retries from its summary line (s23). */
const BLOG_RETRY_PLATFORMS = new Set(["wordpress", "wordpress-com", "webflow", "github_pages"]);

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

/** The chip state of a Publish now result row ("already" is the locked "Already published"). */
const ROW_CHIP_STATE: Record<PublishRowStatus, PublishChipState> = {
  publishing: "publishing",
  published: "published",
  already: "reached",
  skipped: "skipped",
  failed: "failed",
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

/** "1 post is not ready", "2 posts are not ready". */
export function notReadyReason(count: number): string {
  return count === 1 ? "1 post is not ready" : `${count} posts are not ready`;
}

export const CHOOSE_A_POST = "Choose at least one post";
export const NONE_INCLUDED_REASON = "Add at least one platform to publish this Campaign.";

interface GitHubPanelProps {
  idSuffix: string;
  repoName: string | null;
  targetFilePath: string;
  detectedFramework: string;
  authorOverride: string;
  onAuthorChange: (value: string) => void;
  categoriesInput: string;
  onCategoriesChange: (value: string) => void;
  frontMatterPreview: string;
  publishMode: "pr" | "commit";
  onPublishModeChange: (mode: "pr" | "commit") => void;
  isPublishing: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

const GH_LABEL = "text-label text-graphite";
const GH_INPUT = cn(
  "w-full bg-transparent px-0 py-1.5",
  "border-0 border-b border-border text-sm text-ink",
  "placeholder:text-graphite",
  "outline-none focus:border-b-2 focus:border-ink",
  "transition-[border-color,border-width] duration-150",
);

/** The GitHub Pages confirmation, inside the publish bar (approved and republish). */
function GitHubPanel(props: GitHubPanelProps) {
  const [showFrontMatter, setShowFrontMatter] = useState(false);
  const {
    idSuffix,
    repoName,
    targetFilePath,
    detectedFramework,
    authorOverride,
    onAuthorChange,
    categoriesInput,
    onCategoriesChange,
    frontMatterPreview,
    publishMode,
    onPublishModeChange,
    isPublishing,
    onConfirm,
    onCancel,
  } = props;
  return (
    <div className="space-y-4 border-t border-border bg-paper px-6 py-6">
      <div className="space-y-1">
        <p className={GH_LABEL}>Publishing to</p>
        <p className="text-sm font-medium text-ink">{repoName ?? "GitHub"}</p>
      </div>
      <div className="space-y-1">
        <p className={GH_LABEL}>File</p>
        <p className="font-mono text-[13px] text-ink" role="region" aria-label="Publish target file path">
          {targetFilePath}
        </p>
      </div>

      {/* Author and categories: Jekyll and Hugo only */}
      {(detectedFramework === "jekyll" || detectedFramework === "hugo") && (
        <div className="grid grid-cols-2 gap-x-6 gap-y-4">
          <div className="space-y-1.5">
            <label htmlFor={`gh-fm-author${idSuffix}`} className={GH_LABEL}>
              Author
              <span className="ml-1 font-normal text-graphite">optional</span>
            </label>
            <input
              id={`gh-fm-author${idSuffix}`}
              type="text"
              value={authorOverride}
              onChange={(e) => onAuthorChange(e.target.value)}
              placeholder="e.g. Jane Smith"
              aria-label="Post author written to frontmatter author field"
              className={GH_INPUT}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor={`gh-fm-categories${idSuffix}`} className={GH_LABEL}>
              Categories
              <span className="ml-1 font-normal text-graphite">optional</span>
            </label>
            <input
              id={`gh-fm-categories${idSuffix}`}
              type="text"
              value={categoriesInput}
              onChange={(e) => onCategoriesChange(e.target.value)}
              placeholder="guides, facebook"
              aria-label="Post categories for frontmatter, comma-separated slugs"
              className={GH_INPUT}
            />
            <p className="text-[11px] text-graphite">Comma-separated slugs</p>
          </div>
        </div>
      )}

      <div>
        <button
          type="button"
          aria-expanded={showFrontMatter}
          onClick={() => setShowFrontMatter((v) => !v)}
          className="text-sm text-graphite underline underline-offset-2 hover:text-ink"
        >
          {showFrontMatter ? "Hide front matter" : "Show front matter"}
        </button>
        {showFrontMatter && (
          <pre className="mt-2 overflow-x-auto border border-border bg-paper p-3 font-mono text-[12px] text-ink">
            {frontMatterPreview}
          </pre>
        )}
      </div>

      <div role="radiogroup" aria-label="Publish mode" className="flex gap-3">
        {(["pr", "commit"] as const).map((mode) => {
          const isSelected = publishMode === mode;
          return (
            <button
              key={mode}
              type="button"
              role="radio"
              aria-checked={isSelected}
              onClick={() => onPublishModeChange(mode)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onPublishModeChange(mode);
                }
              }}
              className={cn(
                "flex-1 border p-3 text-left transition-all",
                isSelected ? "border-ink bg-highlighter shadow-brutal" : "border-border bg-white",
              )}
            >
              <p className="text-sm font-medium text-ink">{mode === "pr" ? "Open pull request" : "Commit directly"}</p>
              <p className="mt-0.5 text-[12px] text-graphite">
                {mode === "pr" ? "Creates a PR for review before going live" : "Commits straight to the default branch"}
              </p>
            </button>
          );
        })}
      </div>

      <div className="flex items-center gap-4">
        <Button onClick={onConfirm} loading={isPublishing} loadingLabel="Publishing">
          Confirm and publish
        </Button>
        <Button variant="quiet" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

interface ApprovalPanelProps {
  campaign: Campaign;
  onOptimisticStatus?: (status: CampaignStatus) => void;
  jobIsActive?: boolean;
  /** Platforms whose post section is on the page and editable now. */
  editablePostSections?: readonly string[];
  /** Shows a platform's post section (switching the mobile tab first). */
  onGoToPost?: (platform: string) => void;
}

/**
 * The Campaign page's actions in its sticky publish bar (s22): Approve and
 * Reject in Needs review; Publish now and Schedule once Approved; the
 * schedule, the published summary and Rewrite otherwise. Chips name each
 * included post with its ready-line state; the ready line is built from the
 * backend validation only, so the card, the chip and Publish now agree.
 */
export function ApprovalPanel({
  campaign,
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
  const showUpgradePromptModal = useUIStore((s) => s.showUpgradePrompt);
  // A trial that ended, a payment due or a canceled plan (s37): approve and
  // publish are disabled with this reason; the upgrade banner explains more.
  const planBlocked = usePlanBlockedReason();
  // A refusal the cached subscription did not foresee: show the upgrade
  // prompt and refetch the subscription so the banner and reasons appear.
  const showUpgradePrompt = useCallback(
    (message: string) => {
      showUpgradePromptModal(message);
      void queryClient.invalidateQueries({ queryKey: ["subscription"] });
    },
    [showUpgradePromptModal, queryClient],
  );
  // The page's autosave: Approve waits for it.
  const tracker = useSaveTracker();
  const saveSummary = useSyncExternalStore(tracker.subscribe, tracker.getSummary, tracker.getSummary);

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
  const [showRepublishControls, setShowRepublishControls] = useState(false);
  const [availablePlatforms, setAvailablePlatforms] = useState<string[]>([]);
  // Ticked chips. Every destination starts ticked, ready or not: a ticked
  // post that is not ready holds Publish now until it is fixed or unticked.
  const [selectedPlatforms, setSelectedPlatforms] = useState<Set<string>>(new Set());
  const [platformLabels, setPlatformLabels] = useState<Record<string, string>>({});
  // One row per platform sent by the last Publish now on this page; replaces
  // the chips while it runs and after it ends, until dismissed.
  const [publishRows, setPublishRows] = useState<PublishRow[] | null>(null);

  const effectiveStatus = campaign.status;

  // Per-platform post state (format, validation, media, video activity): the
  // chips read it for the same ready line as the cards.
  const postFormatsQuery = useCampaignPostFormats(campaign.id);
  const legs = postFormatsQuery.data?.posts ?? [];
  // A social platform is never judged before its state loads. A failed
  // refetch keeps the states already loaded.
  const legsLoaded = postFormatsQuery.data !== undefined;
  const legsFailed = !legsLoaded && postFormatsQuery.isError;
  const legFor = (platform: string) => legs.find((l) => l.platform === platform);
  const mediaLookup = usePostMediaLookup(campaign.id);
  // Platforms removed from this Campaign (s20) are never offered, counted or
  // sent. The post states follow an Add or Remove at once; until they load,
  // the Campaign's stored list stands in.
  const excludedPlatforms = new Set(
    legsLoaded
      ? legs.filter((l) => l.included === false).map((l) => l.platform)
      : (campaign.excluded_platforms ?? []),
  );
  /**
   * The ready line of a destination; a blog destination is always ready. A
   * social post is never Ready before its state is known.
   */
  const readinessOf = (platform: string): ReadyLine => {
    const leg = legFor(platform);
    if (!SOCIAL_PLATFORMS.has(platform)) return { tone: "ready", text: "Ready." };
    if (!leg) {
      return {
        tone: "not_ready",
        text: legsLoaded ? "This post did not load. Refresh the page." : "Checking this post.",
      };
    }
    return readyLine(leg, { media: mediaLookup, hasFeaturedImage: !!campaign.image_url });
  };
  /** "Instagram Reel" (or the account handle with its format), "Blog". */
  const labelOf = (platform: string) => {
    const format = destinationFormat(platform, legFor(platform));
    const name = platformLabels[platform] ?? PLATFORM_LABEL_MAP[platform] ?? platformName(platform);
    return format ? `${name} ${format}` : name;
  };

  // Results of the campaign's last publish job. When republishing, a platform
  // that already has the post is shown as such; on a partly published
  // campaign, one that was sent and did not get it retries from its card.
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
  /** Why a chip cannot be chosen at all, if it cannot. */
  const blockOf = (platform: string): PublishChipState | undefined => {
    if (reachedPlatforms.includes(platform)) return "reached";
    if (SOCIAL_PLATFORMS.has(platform) && !legsLoaded) return legsFailed ? "unknown" : "checking";
    return undefined;
  };
  const chipStateOf = (platform: string): PublishChipState => {
    const block = blockOf(platform);
    if (block) return block;
    const tone = readinessOf(platform).tone;
    return tone === "ready" ? "ready" : tone;
  };
  const ticked = destinations.filter((p) => !blockOf(p) && selectedPlatforms.has(p));
  // Only ready ticked chips are ever sent.
  const selectedReady = ticked.filter((p) => chipStateOf(p) === "ready");
  const tickedNotReady = ticked.filter((p) => chipStateOf(p) !== "ready");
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
  const [activeGitHubJobId, setActiveGitHubJobId] = useState<string | null>(null);
  const [isGitHubPublishing, setIsGitHubPublishing] = useState(false);
  const [githubResult, setGithubResult] = useState<GitHubResult | null>(null);
  const [repoName, setRepoName] = useState<string | null>(null);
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

  const rejectBtnRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // The GitHub Pages file name comes from the shared Campaign title.
  const blogTitle = campaignListTitle(campaign);

  // Connections decide the destination chips (every bar with chips shares them).
  const showsChips =
    effectiveStatus === "pending_approval" ||
    effectiveStatus === "approved" ||
    effectiveStatus === "published" ||
    effectiveStatus === "partially_published";
  useEffect(() => {
    if (showsChips && clientHasPlatforms === null && !connectionsError) {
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
            if (ghConn.direct_commit_default ?? false) setPublishMode("commit");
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
          setSelectedPlatforms(new Set(allDestinations));
        })
        .catch(() => {
          setGithubPublishReady(false);
          setConnectionsError(true);
        });
    }
  }, [showsChips, campaign.client_id, campaign.campaign_type, clientHasPlatforms, connectionsError]);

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
    // Every edit autosaves (s22): approve what is on screen, so the waiting
    // saves finish first. A refused save keeps its message at the field.
    if (!(await tracker.flushAll())) {
      addToast("Some changes were not saved. Retry them, then approve.", "error");
      return;
    }

    // Block approval if any post fails pre-publish validation (Story 27.8).
    // The verdict is the backend's, read fresh after the saves; publish is
    // the true hard gate, so this is a UX fast-fail, not the only guard.
    const postFormats = await queryClient
      .fetchQuery({
        queryKey: postFormatsKey(campaign.id),
        queryFn: () => campaignsApi.getPostFormats(campaign.id),
        staleTime: 0,
      })
      .catch(() =>
        queryClient.getQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(campaign.id)),
      );
    const formatMessages = (postFormats?.posts ?? [])
      .filter((leg) => leg.included !== false && leg.validation?.valid === false)
      .flatMap((leg) => leg.validation?.messages ?? []);
    if (formatMessages.length > 0) {
      addToast(formatMessages.join(" "), "error");
      return;
    }

    const previousStatus = campaign.status;
    setIsApproving(true);
    onOptimisticStatus?.("approved");
    try {
      // The approved bar loads the connections itself once the status changes.
      await campaignsApi.approve(campaign.id);
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      addToast(err instanceof APIError ? err.message : "Approval failed.", "error");
    } finally {
      setIsApproving(false);
    }
  }, [campaign, tracker, router, addToast, onOptimisticStatus, queryClient, invalidateCampaignViews]);

  const handleRejectConfirm = useCallback(async () => {
    const previousStatus = campaign.status;
    setIsRejecting(true);
    setShowRejectDialog(false);
    // Waiting saves finish first, so none lands on a rejected Campaign. A
    // refused save does not hold the rejection: the posts are set aside anyway.
    await tracker.flushAll();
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
  }, [campaign, rejectionReason, router, addToast, onOptimisticStatus, invalidateCampaignViews, tracker]);

  // A failed blog destination has no card: its summary line retries it.
  const blogRetry = usePublishRetry({
    campaignId: campaign.id,
    onActive: invalidatePublishViews,
    onSettled: () => {
      invalidatePublishViews();
      invalidateCampaignViews();
      router.refresh();
    },
  });

  const handleRegenerate = useCallback(async () => {
    setIsRegenerating(true);
    try {
      const result = await campaignsApi.regenerate(campaign.id);
      router.push(`/campaigns/${result.campaign_id}?job_id=${result.job_id}`);
    } catch (err) {
      if (isPlanBlockedError(err)) {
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
    // Only ready chips are sent: the backend would refuse the others.
    const connectedSelected = selectedReady.filter((p) => p !== "headless");
    const headlessSelected = selectedReady.includes("headless");
    sentPlatformsRef.current = connectedSelected;
    sentHeadlessRef.current = headlessSelected;
    setPublishRows([
      ...(headlessSelected ? [{ platform: "headless", status: "publishing" as const }] : []),
      ...connectedSelected.map((platform) => ({ platform, status: "publishing" as const })),
    ]);
    // Which step failed, so the rows keep what is true: a Blog publish that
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
      if (isPlanBlockedError(err)) {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Publish failed.", "error");
      }
      const reason = err instanceof APIError && err.message ? err.message : "Publish failed";
      const failedStep = step;
      setPublishRows((rows) => {
        const headlessRow = (rows ?? []).find((r) => r.platform === "headless");
        if (!headlessRow) return null;
        // The social posts were not sent; only the Blog row stays.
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
      if (isPlanBlockedError(err)) {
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
  // The one reason Publish now and Schedule cannot run now, if any.
  const readinessBlockedReason = noneIncluded
    ? NONE_INCLUDED_REASON
    : legsPending
      ? legsFailed
        ? "Readiness did not load"
        : "Checking which posts are ready"
      : tickedNotReady.length > 0
        ? notReadyReason(tickedNotReady.length)
        : nothingSelected
          ? CHOOSE_A_POST
          : undefined;
  // A blocked plan comes first: nothing else on the page can lift it.
  const publishBlockedReason = planBlocked ?? readinessBlockedReason;
  const targetName =
    selectedReady.length === 1 ? sentenceName(selectedReady[0]) : `${selectedReady.length} platforms`;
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
      // Social first: the page shows that schedule, so a Blog failure after
      // it still leaves the page consistent.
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
      if (isPlanBlockedError(err)) {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Scheduling failed.", "error");
      }
    } finally {
      setIsScheduling(false);
    }
  };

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
            // Newly published only: a Blog published inline counts, a
            // platform that already had the post does not.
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
                ? "Some platforms failed to publish. Retry them from their posts."
                : "Publish failed.",
              "error",
            );
          }
          // Stay on the Campaign: the bar now lists each platform's result.
          router.refresh();
        }
      } catch {
        // polling errors are transient, keep polling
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
            // parse error, just refresh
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
        // polling errors are transient, keep polling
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
  // Connect from here comes back to this Campaign page.
  const connectLink = connectionsHref(campaign.client_id, "campaign", campaign.id);

  /** A post's first media item for its chip; the platform icon shows without one. */
  const thumbOf = (platform: string): PublishChipData["thumb"] => {
    const first = legFor(platform)?.media_refs?.[0];
    const media = first ? mediaLookup(first) : undefined;
    return media
      ? { kind: media.kind, src: media.src, alt: media.alt, durationSeconds: media.durationSeconds ?? null }
      : null;
  };
  /** "Go to Instagram post", when that post is on the page and editable. */
  const goToPostOf = (platform: string): PublishChipData["goToPost"] =>
    onGoToPost && editablePostSections?.includes(platform)
      ? { label: `Go to ${platformName(platform)} post`, onClick: () => onGoToPost(platform) }
      : undefined;

  /** One chip per destination still in this publish (kit 6.3). */
  const chips: PublishChipData[] = destinations.map((platform) => {
    const state = chipStateOf(platform);
    return {
      platform,
      label: labelOf(platform),
      state,
      reason: state === "not_ready" || state === "waiting" ? readinessOf(platform).text : undefined,
      thumb: thumbOf(platform),
      goToPost: goToPostOf(platform),
    };
  });

  /**
   * The chips of a Publish now on this page (s23): each sent post shows
   * Publishing, then Published with "View live", Failed or Skipped with its
   * reason. A post the worker already sent reads Published while the job runs.
   */
  const runChips = (rows: PublishRow[]): PublishChipData[] =>
    rows.map((row) => {
      const leg = legFor(row.platform);
      const status: PublishRowStatus =
        row.status === "publishing" && leg?.status === "published" ? "published" : row.status;
      return {
        platform: row.platform,
        label: labelOf(row.platform),
        state: ROW_CHIP_STATE[status],
        stateText:
          status === "publishing"
            ? (activityText(leg) ?? undefined)
            : status === "published" && row.reason
              ? `Published, ${row.reason.charAt(0).toLowerCase()}${row.reason.slice(1)}`
              : undefined,
        reason: status === "failed" || status === "skipped" ? (row.reason ?? undefined) : undefined,
        thumb: thumbOf(row.platform),
        goToPost: status === "failed" ? goToPostOf(row.platform) : undefined,
        extra:
          status !== "published" ? undefined : row.platform === "headless" ? (
            headlessResult ? (
              <Link
                href={`/articles/${headlessResult.articleId}`}
                className="text-sm text-ink underline underline-offset-4 hover:no-underline"
              >
                View in Blog
              </Link>
            ) : undefined
          ) : (
            <ViewLiveLink href={leg?.permalink} platformName={platformName(row.platform)} className="text-sm" />
          ),
      };
    });

  /**
   * Where a published, partly published or failed Campaign went (s23): one
   * line per platform, "Instagram Reel: Published Thu 18 Jun, 9:02 AM. View
   * live" or "LinkedIn Post: Failed". Social posts read their post state;
   * the Blog and the blog platforms read the last publish job.
   */
  const platformLines = (): { key: string; node: ReactNode }[] => {
    const lines: { key: string; node: ReactNode }[] = [];
    const lineLabel = (text: string) => <span className="font-medium text-ink">{`${text}:`}</span>;
    const failedNode = (platform: string) => {
      const goTo = goToPostOf(platform);
      return (
        <>
          <span className="text-danger">Failed</span>
          {goTo ? (
            <>
              {" "}
              <button
                type="button"
                onClick={goTo.onClick}
                className="text-ink underline underline-offset-4 hover:no-underline"
              >
                {goTo.label}
              </button>
            </>
          ) : null}
        </>
      );
    };
    // A failed blog destination: "Retry WordPress" and its attempt line.
    const blogFailedNode = (platform: string, result: string) => {
      const job = campaign.publish_job;
      const canRetry = !!job && (effectiveStatus === "failed" || effectiveStatus === "partially_published");
      const attempts = job?.attempt_count ?? 0;
      const running = isPublishJobOpen(job);
      const name = platformName(platform);
      const outcomeUnknown = result === OUTCOME_UNKNOWN;
      return (
        <>
          <span className="text-danger">Failed</span>
          {retryOffered(attempts, canRetry, running) ? (
            <>
              {" "}
              <Button
                variant="secondary"
                size="sm"
                iconStart={RefreshCw}
                loading={!!blogRetry.retrying[platform]}
                loadingLabel={`Retrying ${name}`}
                aria-label={
                  outcomeUnknown ? `I checked ${name} and the post is not there. Post again anyway.` : undefined
                }
                onClick={() => void blogRetry.retry(platform, outcomeUnknown)}
              >
                {outcomeUnknown ? "Post again anyway" : `Retry ${name}`}
              </Button>
            </>
          ) : null}
          {canRetry ? (
            <span className="mt-1 block text-xs text-graphite">{retryAttemptText(attempts, running)}</span>
          ) : null}
        </>
      );
    };
    for (const leg of legs) {
      if (leg.included === false || excludedPlatforms.has(leg.platform)) continue;
      // Older posts may not carry their status: the job result says it too.
      const published = leg.status === "published" || REACHED_RESULTS.has(lastJobResults[leg.platform] ?? "");
      const failed = !published && (leg.status === "failed" || !!leg.publish_error);
      if (!published && !failed) continue;
      const at = published ? formatScheduledDetail(leg.published_at) : undefined;
      lines.push({
        key: leg.platform,
        node: (
          <>
            {lineLabel(destinationLabel(leg.platform, leg))}{" "}
            {published ? (
              <>
                {at ? `Published ${at}.` : "Published."}{" "}
                <ViewLiveLink href={leg.permalink} platformName={platformName(leg.platform)} />
              </>
            ) : (
              failedNode(leg.platform)
            )}
          </>
        ),
      });
    }
    for (const [platform, result] of Object.entries(lastJobResults)) {
      if (NON_PLATFORM_RESULT_KEYS.has(platform) || excludedPlatforms.has(platform)) continue;
      // A social post with a state reads it above.
      if (SOCIAL_PLATFORMS.has(platform) && legFor(platform)) continue;
      if (platform === "headless" && headlessResult) continue;
      const reached = REACHED_RESULTS.has(result);
      lines.push({
        key: platform,
        node: (
          <>
            {lineLabel(destinationLabel(platform, legFor(platform)))}{" "}
            {reached ? "Published." : BLOG_RETRY_PLATFORMS.has(platform) ? blogFailedNode(platform, result) : failedNode(platform)}
          </>
        ),
      });
    }
    if (headlessResult) {
      lines.push({
        key: "headless",
        node: (
          <>
            {lineLabel("Blog")} Published.{" "}
            <Link
              href={`/articles/${headlessResult.articleId}`}
              className="text-ink underline underline-offset-4 hover:no-underline"
            >
              View in Blog
            </Link>
          </>
        ),
      });
    }
    return lines;
  };

  const renderConnectionsError = () => (
    <p className="flex flex-wrap items-center gap-2 text-sm text-danger" role="alert">
      Couldn&apos;t load your connected accounts.
      <Button variant="quiet" size="sm" iconStart={RefreshCw} onClick={() => setConnectionsError(false)}>
        Retry
      </Button>
    </p>
  );

  /** After a Publish now ends, the bar can go back to its options. */
  const backToOptions = (
    <Button variant="quiet" size="sm" onClick={() => setPublishRows(null)}>
      Back to publish options
    </Button>
  );

  /** The lines under the chips: why the bar cannot publish yet. */
  const renderPublishNotes = () => (
    <>
      {connectionsError && renderConnectionsError()}
      {legsFailed && (
        <p className="flex flex-wrap items-center gap-2 text-sm text-danger" role="alert">
          Couldn&apos;t check which posts are ready.
          <Button variant="quiet" size="sm" iconStart={RefreshCw} onClick={() => void postFormatsQuery.refetch()}>
            Retry
          </Button>
        </p>
      )}
      {!hasSocialDestination && availablePlatforms.includes("headless") && (
        <p className="text-sm text-graphite">
          No social accounts connected yet.{" "}
          <Link href={connectLink} className="text-ink underline underline-offset-4 hover:no-underline">
            Connect a platform
          </Link>
        </p>
      )}
    </>
  );

  /** Publish to GitHub, Schedule and Publish now (approved and republish bars). */
  const renderPublishActions = (mode: "approved" | "republish") => (
    <>
      {githubPublishReady && (
        <Button
          variant="secondary"
          iconStart={GitBranch}
          onClick={() => {
            if (mode === "republish") setGithubResult(null);
            setShowGitHubPanel((v) => !v);
          }}
          disabled={mode === "approved" && (isPublishing || isGitHubPublishing)}
          disabledReason={planBlocked ?? undefined}
        >
          Publish to GitHub
        </Button>
      )}
      <Button
        variant="secondary"
        aria-expanded={showSchedulePicker}
        disabledReason={publishBlockedReason ?? (publishJobOpen ? "A publish is still running" : undefined)}
        onClick={() => {
          if (mode === "republish") setScheduledAt("");
          setShowSchedulePicker((v) => !v);
        }}
      >
        Schedule
      </Button>
      <Button
        loading={isPublishing}
        loadingLabel="Publishing"
        disabledReason={isPublishing ? undefined : publishBlockedReason}
        disabled={isGitHubPublishing}
        onClick={() => void handlePublishNow()}
      >
        Publish now
      </Button>
    </>
  );

  const renderSchedulePicker = () =>
    showSchedulePicker ? (
      <SchedulePicker
        value={scheduledAt}
        onChange={setScheduledAt}
        onConfirm={handleConfirmSchedule}
        onCancel={() => setShowSchedulePicker(false)}
        confirmLabel={scheduleConfirmLabel}
        isSubmitting={isScheduling}
      />
    ) : null;

  const renderGitHubPanel = (idSuffix: string) =>
    showGitHubPanel && !githubResult ? (
      <GitHubPanel
        idSuffix={idSuffix}
        repoName={repoName}
        targetFilePath={buildTargetFilePath(detectedFramework, publishPath, blogTitle)}
        detectedFramework={detectedFramework}
        authorOverride={authorOverride}
        onAuthorChange={setAuthorOverride}
        categoriesInput={categoriesInput}
        onCategoriesChange={setCategoriesInput}
        frontMatterPreview={buildFrontMatterPreview(
          detectedFramework,
          blogTitle,
          extractMetaDescription(campaign.blog_html),
          campaign.voice_score?.tags ?? [],
          authorOverride.trim() || undefined,
          parsedCategories.length > 0 ? parsedCategories : undefined,
        )}
        publishMode={publishMode}
        onPublishModeChange={setPublishMode}
        isPublishing={isGitHubPublishing}
        onConfirm={handleConfirmGitHubPublish}
        onCancel={() => setShowGitHubPanel(false)}
      />
    ) : null;

  const headlessLink = headlessResult ? (
    <Link href={`/articles/${headlessResult.articleId}`} className="text-sm text-graphite underline underline-offset-4 hover:text-ink">
      View in Blog ({headlessResult.slug})
    </Link>
  ) : null;

  // Post-approved state
  if (effectiveStatus === "approved") {
    const isScheduled = campaign.scheduled_at != null;

    if (isScheduled) {
      // "Change time" and "Unschedule" sit in the page header (s24).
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
        ? scheduledTargets.filter((p) => SOCIAL_PLATFORMS.has(p) && readinessOf(p).tone !== "ready")
        : [];
      return (
        <PublishBar
          summary={
            <div className="flex flex-col gap-1">
              <p className="text-sm text-graphite">
                <span className="font-medium text-ink">Scheduled for</span>{" "}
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
                <p className="text-sm text-graphite" data-scheduled-platforms="">
                  {scheduledLine}
                </p>
              )}
              {scheduledNeeds.length > 0 && (
                <ul aria-label="Not ready to publish" className="space-y-1">
                  {scheduledNeeds.map((p) => (
                    <li key={p} className="text-sm text-danger">
                      {`${destinationLabel(p, legFor(p))}. ${readinessOf(p).text} It will be skipped unless fixed.`}
                      {onGoToPost && editablePostSections?.includes(p) ? (
                        <>
                          {" "}
                          <button
                            type="button"
                            onClick={() => onGoToPost(p)}
                            className="text-ink underline underline-offset-4 hover:no-underline"
                          >
                            {`Go to ${platformName(p)} post`}
                          </button>
                        </>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
              <Link
                href="/calendar"
                className="self-start text-sm text-graphite underline underline-offset-4 hover:text-ink"
              >
                View in calendar
              </Link>
            </div>
          }
        />
      );
    }

    const hasPrOpen = !!campaign.github_pr_url && !githubResult;
    const prDisplayUrl = githubResult?.type === "pr" ? githubResult.prUrl : campaign.github_pr_url ?? "";
    const loadingDestinations = !connectionsError && clientHasPlatforms === null;
    const noDestinations = !connectionsError && clientHasPlatforms !== null && availablePlatforms.length === 0;

    return (
      <PublishBar
        chips={publishRows ? runChips(publishRows) : loadingDestinations || noDestinations ? [] : chips}
        chipsLabel={publishRows ? "Publish results" : undefined}
        chipsLive={!!publishRows}
        selected={selectedPlatforms}
        onToggleChip={togglePlatform}
        chipsLocked={isPublishing || isGitHubPublishing}
        summary={
          publishRows ? undefined : loadingDestinations ? (
            <div className="flex flex-col gap-1">
              {hasPrOpen && <PullRequestLink href={prDisplayUrl} />}
              <SkeletonGroup label="publish options" className="flex items-center gap-2">
                <Skeleton className="h-8 w-24" />
                <Skeleton className="h-8 w-20" />
              </SkeletonGroup>
            </div>
          ) : noDestinations ? (
            <p className="text-sm text-ink">Connect a platform to publish. Your Campaign is approved and ready.</p>
          ) : (
            <div className="flex flex-col gap-1">
              {hasPrOpen && <PullRequestLink href={prDisplayUrl} />}
              {renderPublishNotes()}
              {noneIncluded && <p className="text-sm text-danger">{NONE_INCLUDED_REASON}</p>}
              {headlessLink}
            </div>
          )
        }
        actions={
          publishRows ? (isPublishing ? undefined : backToOptions) : noDestinations ? (
            <Button href={connectLink}>Connect a platform</Button>
          ) : loadingDestinations ? undefined : (
            renderPublishActions("approved")
          )
        }
      >
        {renderSchedulePicker()}
        {renderGitHubPanel("")}

        {/* PR result state */}
        {(githubResult?.type === "pr" || hasPrOpen) && prDisplayUrl && (
          <div className="border-t border-border px-6 py-3">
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
          <div className="border-t border-border px-6 py-3">
            <p className="text-sm text-ink">
              {"Published to "}
              {githubResult.repoName}{" "}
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
      </PublishBar>
    );
  }

  // Published, partly published and failed publish: one line per platform
  // (s23). A failed post retries from its card.
  const renderPlatformSummary = () => {
    const lines = platformLines();
    if (lines.length > 0) {
      return (
        <ul aria-label="Where this Campaign went" className="space-y-1 text-sm text-graphite">
          {lines.map((line) => (
            <li key={line.key}>{line.node}</li>
          ))}
        </ul>
      );
    }
    // A failed publish with no platform lines never reads "Published": it
    // says so, with the job's own reason when it has one.
    if (effectiveStatus === "failed") {
      const reason = campaign.publish_failure_reason?.trim();
      return (
        <p className="text-sm text-danger">
          Publishing failed.{reason ? ` ${reason}` : ""}
        </p>
      );
    }
    // Campaigns published before results were kept: the platforms the job
    // reached, or plain "Published", with the time.
    const basePublishedLine = publishedPlatforms.length > 0
      ? `Published to ${publishedPlatforms.join(", ")}`
      : "Published";
    return (
      <p className="text-sm text-graphite">
        <span className="font-medium text-ink">{basePublishedLine}</span>{" "}
        <span>
          {new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(
            asUtcDate(campaign.updated_at),
          )}
        </span>
      </p>
    );
  };

  if (effectiveStatus === "published" || effectiveStatus === "partially_published") {
    const runningHere = !!publishRows && isPublishing;
    return (
      <PublishBar
        summary={renderPlatformSummary()}
        actions={
          <Button
            variant="quiet"
            size="sm"
            aria-expanded={showRepublishControls}
            onClick={() => setShowRepublishControls((v) => !v)}
          >
            {showRepublishControls ? "Hide publish options" : "Publish to more platforms"}
          </Button>
        }
      >
        {runningHere && publishRows ? (
          <PublishBar embedded chips={runChips(publishRows)} chipsLabel="Publish results" chipsLive />
        ) : showRepublishControls ? (
          <PublishBar
            embedded
            chips={chips}
            selected={selectedPlatforms}
            onToggleChip={togglePlatform}
            chipsLocked={isPublishing || isGitHubPublishing}
            summary={
              <div className="flex flex-col gap-1">
                <p className="text-sm text-graphite">Publish to more platforms</p>
                {renderPublishNotes()}
                {noneIncluded && <p className="text-sm text-danger">{NONE_INCLUDED_REASON}</p>}
                {headlessLink}
              </div>
            }
            actions={renderPublishActions("republish")}
          >
            {renderGitHubPanel("-republish")}
            {renderSchedulePicker()}
          </PublishBar>
        ) : null}
      </PublishBar>
    );
  }

  // Post-rejected state
  if (effectiveStatus === "rejected") {
    return (
      <PublishBar
        summary={
          <p className="text-sm text-danger">
            Campaign rejected{campaign.rejection_reason ? `. ${campaign.rejection_reason}` : "."}
          </p>
        }
        actions={
          <Button
            iconStart={RefreshCw}
            loading={isRegenerating}
            loadingLabel="Rewriting"
            onClick={() => void handleRegenerate()}
          >
            Rewrite from the same notes
          </Button>
        }
      />
    );
  }

  // Failed: a failed publish lists each platform (each card retries its
  // post); a Campaign whose writing failed has no bar.
  if (effectiveStatus === "failed") {
    return campaign.publish_job ? <PublishBar summary={renderPlatformSummary()} /> : null;
  }

  // Pending approval state. Approve waits for the autosaves to finish.
  const savingChanges = saveSummary.unsaved && saveSummary.status !== "error";
  const approveBlockedReason = jobIsActive
    ? undefined
    : (planBlocked ??
      (savingChanges
        ? "Saving changes"
        : saveSummary.status === "error"
          ? "Some changes are not saved. Retry them first."
          : undefined));
  return (
    <>
      <PublishBar
        chips={clientHasPlatforms === null ? [] : chips}
        selected={selectedPlatforms}
        // The choice matters only after approval: here the chips are a record.
        chipsLocked
        summary={connectionsError || legsFailed ? <div className="flex flex-col gap-1">{renderPublishNotes()}</div> : undefined}
        actions={
          <>
            <Button
              ref={rejectBtnRef}
              variant="secondary"
              iconStart={XCircle}
              loading={isRejecting}
              loadingLabel="Rejecting"
              disabled={isApproving || jobIsActive}
              disabledReason={savingChanges ? "Saving changes" : undefined}
              onClick={() => setShowRejectDialog(true)}
            >
              Reject
            </Button>
            <Button
              iconStart={CheckCircle2}
              loading={isApproving}
              loadingLabel="Approving"
              disabled={isRejecting || jobIsActive}
              disabledReason={approveBlockedReason}
              onClick={() => void handleApprove()}
            >
              Approve
            </Button>
          </>
        }
      />

      <Modal
        isOpen={showRejectDialog}
        onClose={() => {
          setShowRejectDialog(false);
          setRejectionReason("");
        }}
        title="Reject this Campaign?"
        titleId="reject-dialog-heading"
        triggerRef={rejectBtnRef}
        initialFocusRef={textareaRef}
      >
        <textarea
          ref={textareaRef}
          aria-label="Reason (optional)"
          placeholder="Reason (optional). This helps us improve future writing"
          rows={3}
          className="mt-4 w-full resize-none border-b border-ink bg-transparent px-0 py-2 text-sm text-ink focus:border-b-2 focus:outline-none"
          value={rejectionReason}
          onChange={(e) => setRejectionReason(e.target.value)}
        />
        <div data-modal-actions className="mt-6 flex items-center justify-end gap-3">
          <Button
            variant="secondary"
            onClick={() => {
              setShowRejectDialog(false);
              setRejectionReason("");
            }}
          >
            Cancel
          </Button>
          <Button variant="danger" onClick={() => void handleRejectConfirm()}>
            Reject Campaign
          </Button>
        </div>
      </Modal>
    </>
  );
}
