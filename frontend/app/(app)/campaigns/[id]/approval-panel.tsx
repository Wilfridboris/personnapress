"use client";

import { isBeingSent, isPublishJobOpen, parseJobResults } from "@/lib/publishJob";
import { useState, useRef, useCallback, useEffect, useId, useMemo, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { GitBranch, CheckCircle2, XCircle, RefreshCw } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { usePostMediaLookup } from "@/hooks/usePostMediaLookup";
import {
  SOCIAL_PLATFORMS,
  destinationLabel,
  platformName,
  postToastKey,
} from "@/lib/publishReadiness";
import { readyLine, type ReadyLine } from "@/lib/readyLine";
import { SAVE_FIRST, useSaveTracker } from "@/lib/saveTracker";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { articlesApi, campaignsApi, clientsApi, jobsApi, publishingApi, fetchAPI, APIError } from "@/lib/api";
import type { ScheduleRunInput } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { usePlanBlockedReason } from "@/hooks/useSubscription";
import { isPlanBlockedError } from "@/lib/plans/blocked";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { DisclosureButton } from "@/components/ui/Disclosure";
import { PublishBar, type PublishChipData, type PublishChipState } from "@/components/campaigns/PublishBar";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { SchedulePicker, getLocalDateTimeString } from "@/components/campaigns/SchedulePicker";
import { ViewLiveLink } from "@/components/campaigns/ViewLiveLink";
import { retryAttemptText, retryOffered } from "@/components/campaigns/PostFailureAlert";
import { UnknownResultLine } from "@/components/campaigns/UnknownResult";
import { useConfirmLive } from "@/hooks/useConfirmLive";
import { isSameDestination } from "@/lib/accountLink";
import { usePublishRetry } from "@/hooks/usePublishRetry";
import { cn } from "@/lib/utils";
import { campaignState } from "@/lib/campaignFollow";
import { accountLine } from "@/lib/destinationCard";
import {
  BLOG,
  BLOG_IS_LIVE,
  NO_TIMES,
  SCHEDULE_PANEL_ID,
  TIMES_GONE,
  changedText,
  changedTimes,
  goingOutText,
  goneText,
  isSameMinute,
  knownTimes,
  listNames,
  losesTimeText,
  postWaits,
  publishedText,
  refusalsByPost,
  runsAreKnown,
  scheduleRuns,
  timeGroups,
  waitingTime,
  type KnownTimes,
  type TimeGroup,
} from "@/lib/campaignRuns";
import { timeState } from "@/lib/articleSchedule";
import { asUtcDate } from "@/lib/utcDate";
import { refreshContent } from "@/lib/refreshContent";
import { campaignDisplayStatus, formatScheduledDetail, nextServerTime, onlyUnknownResults, timeZoneText } from "@/lib/status";
import { useHydrated } from "@/hooks/useHydrated";
import { useNowForTimes } from "@/hooks/useNowForTimes";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import type { Campaign, CampaignStatus, CampaignPostFormatState, PlatformConnectionStatus } from "@/lib/types";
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
    youtube: "YouTube",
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

type PublishRowStatus = "publishing" | "published" | "already" | "skipped" | "failed";

interface PublishRow {
  platform: string;
  status: PublishRowStatus;
  reason?: string | null;
  /** Sent, but the platform never answered. */
  unanswered?: boolean;
}

/** Refusals of a schedule that mean: the Campaign is not any more what the page shows. */
const OUTDATED_CODES = new Set(["NOT_SCHEDULED", "ALREADY_SCHEDULED", "INVALID_STATUS_TRANSITION"]);
/** Refusals of the Blog that mean: there is nothing to go live. */
const NO_BLOG_CODES = new Set(["NO_CONTENT"]);

/** Said wherever a post was sent with no answer and its two choices are elsewhere. */
const MAY_BE_LIVE = "May already be live";
const ANSWER_FIRST = "It may already be live. Check it, then choose It is live or Post again anyway.";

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
  if (value === "outcome_unknown") return { platform, status: "failed", reason: ANSWER_FIRST, unanswered: true };
  if (value === "over_limit") return { platform, status: "failed", reason: "Post text is over the limit" };
  if (value === undefined) return { platform, status: "failed", reason: "No result was reported" };
  const reason = value.length > 120 ? `${value.slice(0, 117)}...` : value;
  return { platform, status: "failed", reason };
}

/** Result values that mean the post is on that platform. */
const REACHED_RESULTS = new Set(["success", "success_text_only", "already_published"]);
/** Keys of a job result that are not platforms. */
const NON_PLATFORM_RESULT_KEYS = new Set(["general", "error"]);

/** One line of what became of the posts: its name and state, and where to see more. */
interface PlatformLine {
  key: string;
  node: ReactNode;
  link?: ReactNode;
  failed?: boolean;
  /** Nobody knows whether it is out, and its card has the two answers. */
  unknown?: boolean;
  /** The same in short, for the closed list on a phone, when the line itself holds the answers. */
  brief?: { node: ReactNode; link: ReactNode };
}

/** A line of the times: its name and state on the left, its link on the right, all of one height. */
const TIME_LINE = "flex min-h-7 items-center justify-between gap-x-6 max-md:min-h-11 focus:outline-none";

/** Its link: always on one line. */
const LINE_END = "shrink-0 whitespace-nowrap";

const LINE_LINK =
  "text-ink underline underline-offset-4 hover:no-underline max-md:inline-flex max-md:min-h-11 max-md:items-center";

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
  /** What happens to the hosted Blog, when this publish puts it live too. */
  blogNote: string | null;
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

/** The GitHub Pages confirmation, inside the publish bar of an approved Campaign. */
function GitHubPanel(props: GitHubPanelProps) {
  const [showFrontMatter, setShowFrontMatter] = useState(false);
  const {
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
    blogNote,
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
            <label htmlFor="gh-fm-author" className={GH_LABEL}>
              Author
              <span className="ml-1 font-normal text-graphite">optional</span>
            </label>
            <input
              id="gh-fm-author"
              type="text"
              value={authorOverride}
              onChange={(e) => onAuthorChange(e.target.value)}
              placeholder="e.g. Jane Smith"
              aria-label="Post author written to frontmatter author field"
              className={GH_INPUT}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="gh-fm-categories" className={GH_LABEL}>
              Categories
              <span className="ml-1 font-normal text-graphite">optional</span>
            </label>
            <input
              id="gh-fm-categories"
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

      {blogNote ? (
        <p role="status" className="text-sm text-ink">
          {blogNote}
        </p>
      ) : null}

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
  /** "Change time" is open: the bar shows everything that is not out yet, with its time. */
  editingSchedule?: boolean;
  onEditingScheduleChange?: (editing: boolean) => void;
  /** A change of the times was refused for what is true now, not for one post. */
  onScheduleRefused?: (err: APIError) => void;
  /** What the header calls the action, also the title of the panel. */
  changeLabel?: string;
  /** The header is changing the schedule: the panel waits. */
  scheduleBusy?: boolean;
  /** The panel is saving times: the header waits. */
  onScheduleSaving?: (saving: boolean) => void;
  /** Asked after waiting saves: true when one of them sent the Campaign back to review. */
  isBackInReview?: () => boolean;
}

/** What a newer read of the Campaign brings to the panel before the page itself has it. */
const SCHEDULE_FIELDS = [
  "scheduled_at",
  "scheduled_platforms",
  "schedule_runs",
  "article_scheduled_at",
  "article_status",
  "article_unscheduled_reason",
  "with_blog",
  "publish_job",
  "publishing_platforms",
  "published_platforms",
  "unknown_result_platforms",
  "failed_platforms",
] as const satisfies readonly (keyof Campaign)[];

/** A server time as the value a time field takes; undefined for none, or one that has passed. */
function fieldTime(iso: string | null | undefined, now: number): string | undefined {
  const at = nextServerTime([iso], new Date(now));
  return at ? getLocalDateTimeString(asUtcDate(at)) : undefined;
}

/**
 * The Campaign page's actions in its sticky publish bar (s22): Approve and
 * Reject in Needs review; Publish now and Schedule once Approved; the
 * schedule, the published summary and Rewrite otherwise. Chips name each
 * included post with its ready-line state; the ready line is built from the
 * backend validation only, so the card, the chip and Publish now agree.
 */
export function ApprovalPanel({
  campaign: given,
  onOptimisticStatus,
  jobIsActive = false,
  editablePostSections,
  onGoToPost,
  editingSchedule = false,
  onEditingScheduleChange,
  onScheduleRefused,
  changeLabel = "Change time",
  scheduleBusy = false,
  onScheduleSaving,
  isBackInReview,
}: ApprovalPanelProps) {
  // Read just before saving, when it was not what the panel showed. The page's own data takes over when it changes.
  const [newer, setNewer] = useState<Campaign | null>(null);
  const givenState = campaignState(given);
  const [seenState, setSeenState] = useState(givenState);
  const pageChanged = seenState !== givenState;
  if (pageChanged) {
    setSeenState(givenState);
    setNewer(null);
  }
  const campaign: Campaign =
    newer && !pageChanged
      ? { ...given, ...Object.fromEntries(SCHEDULE_FIELDS.map((field) => [field, newer[field]])) }
      : given;
  // What the bar says about a time changes when that time comes, on an open page too.
  const now = useNowForTimes([
    campaign.scheduled_at,
    campaign.article_scheduled_at,
    ...(campaign.schedule_runs ?? []).map((run) => run.scheduled_at),
  ]);
  const isAhead = (iso: string | null | undefined) => timeState(iso, now) === "ahead";
  const router = useRouter();
  const queryClient = useQueryClient();
  // FN-7: router.refresh() re-renders server data only; the post-formats state
  // (readiness verdict) and the media pool live in the TanStack Query cache.
  const invalidatePublishViews = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
    void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaign.id) });
  }, [queryClient, campaign.id]);
  const addToast = useUIStore((s) => s.addToast);
  const settleToasts = useUIStore((s) => s.settleToasts);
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
  // The page's autosave: Approve and everything that publishes wait for it.
  const tracker = useSaveTracker();
  const saveSummary = useSyncExternalStore(tracker.subscribe, tracker.getSummary, tracker.getSummary);

  const [isApproving, setIsApproving] = useState(false);
  const [isRejecting, setIsRejecting] = useState(false);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [isPublishingHere, setIsPublishing] = useState(false);
  // A publish job still running (or cut off, until the server closes it):
  // publishing again now would post to every platform a second time.
  const publishJobOpen = isBeingSent(campaign);
  const isPublishing = isPublishingHere || publishJobOpen;
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [showRejectDialog, setShowRejectDialog] = useState(false);
  const [rejectionReason, setRejectionReason] = useState("");
  const [clientHasPlatforms, setClientHasPlatforms] = useState<boolean | null>(null);
  // A failed connections fetch is shown as such, never as "nothing connected".
  const [connectionsError, setConnectionsError] = useState(false);
  const [githubPublishReady, setGithubPublishReady] = useState(false);
  const [showSchedulePicker, setShowSchedulePicker] = useState(false);
  // The times typed here; null and absent ones stand for what is saved.
  const [scheduledAt, setScheduledAt] = useState<string | null>(null);
  // Set when the panel opens: a post that goes out meanwhile must not change how the others are typed.
  const [separateTimes, setSeparateTimes] = useState(false);
  const [ownTimes, setOwnTimes] = useState<Readonly<Record<string, string>>>({});
  // Why the server refused, per platform it named.
  const [refusals, setRefusals] = useState<Readonly<Record<string, string>>>({});
  // The posts the server refused because it is sending them.
  const [goingOut, setGoingOut] = useState<readonly string[]>([]);
  // The page says itself by now what is being sent.
  if (pageChanged && given.publishing_platforms && goingOut.length > 0) setGoingOut([]);
  // The posts that were on their way at the last save: the panel says so until the next one.
  const [leftOut, setLeftOut] = useState<readonly string[]>([]);
  // The times the person knows of, and whose somebody else changed since.
  const [known, setKnown] = useState<KnownTimes>(NO_TIMES);
  const [changedElsewhere, setChangedElsewhere] = useState<readonly string[]>([]);
  // What had a time at any moment since the panel opened.
  const [hadTime, setHadTime] = useState<readonly string[]>([]);
  // The panel closed because nothing was left to change, with times typed in it.
  const [closedWith, setClosedWith] = useState<{ text: string } | null>(null);
  const [seenBusy, setSeenBusy] = useState(scheduleBusy);
  if (seenBusy !== scheduleBusy) setSeenBusy(scheduleBusy);
  // "Add a time" was pressed next to these posts.
  const [addTimeFor, setAddTimeFor] = useState<readonly string[] | null>(null);
  const [isScheduling, setSchedulingHere] = useState(false);
  const setIsScheduling = (saving: boolean) => {
    setSchedulingHere(saving);
    onScheduleSaving?.(saving);
  };
  const [showRepublishControls, setShowRepublishControls] = useState(false);
  const [availablePlatforms, setAvailablePlatforms] = useState<string[]>([]);
  // What the person ticked or unticked. Every other destination is ticked,
  // ready or not: a ticked post that is not ready holds Publish now until it is
  // fixed or unticked. Only a Blog somebody unscheduled starts unticked.
  const [tickChoices, setTickChoices] = useState<Readonly<Record<string, boolean>>>({});
  const typedTimes = scheduledAt !== null || Object.keys(ownTimes).length > 0;
  /** Somebody else changed these times: the panel shows them, unless other ones were typed. */
  const takeOver = (changed: string[], from: Campaign) => {
    setKnown(knownTimes(from));
    setHadTime((prev) => [...new Set([...prev, ...Object.keys(knownTimes(from).times)])]);
    setChangedElsewhere((prev) => [...new Set([...prev, ...changed])]);
    // One field cannot show several times.
    if (!typedTimes && new Set(Object.values(knownTimes(from).times).map((at) => fieldTime(at, now))).size > 1) setSeparateTimes(true);
  };
  const [accounts, setAccounts] = useState<Record<string, string>>({});
  // One row per platform sent by the last Publish now on this page; replaces
  // the chips while it runs and after it ends, until dismissed.
  const [publishRows, setPublishRows] = useState<PublishRow[] | null>(null);

  const effectiveStatus = campaign.status;
  // Times are in the browser's time zone: the server cannot know them.
  const hydrated = useHydrated();
  const localTime = (iso: string | null | undefined) => (hydrated ? formatScheduledDetail(iso) : undefined);

  // Set when the Blog was published from this bar, before the page refreshes;
  // newer server data about the article takes over.
  const [headlessResult, setHeadlessResult] = useState<{ articleId: string; slug: string } | null>(null);
  const serverArticle = [
    campaign.article_id,
    campaign.article_slug,
    campaign.article_status,
    campaign.article_scheduled_at,
  ].join("|");
  const [seenArticle, setSeenArticle] = useState(serverArticle);
  if (seenArticle !== serverArticle) {
    setSeenArticle(serverArticle);
    setHeadlessResult(null);
  }
  // The Blog has its own time: it goes out then, not with this bar.
  const blogWaitsAt = headlessResult ? null : (campaign.article_scheduled_at ?? null);
  const blogIsLive = !!headlessResult || campaign.article_status === "published";
  // Somebody took the Blog's time away: it never goes out along with the posts by itself.
  const blogHeldBack = campaign.article_unscheduled_reason === "by_hand" && !blogWaitsAt && !blogIsLive;
  // Or it lost its time another way. The article says so itself, whatever the schedule still says about the Blog.
  const blogLostTime = !!campaign.article_unscheduled_reason && !blogWaitsAt && !blogIsLive;
  const [seenHeldBack, setSeenHeldBack] = useState(blogHeldBack);
  if (seenHeldBack !== blogHeldBack) {
    setSeenHeldBack(blogHeldBack);
    // A tick from before it was unscheduled does not count any more.
    if (blogHeldBack) {
      setTickChoices((prev) => Object.fromEntries(Object.entries(prev).filter(([p]) => p !== "headless")));
    }
  }
  // What still waits for its time. Changing it works on everything that is not
  // out yet, in the same panel as Schedule.
  const runs = effectiveStatus === "approved" ? scheduleRuns(campaign) : [];
  const waitsAt = (platform: string) => (platform === BLOG ? blogWaitsAt : waitingTime(runs, platform));
  const editing =
    editingSchedule &&
    effectiveStatus === "approved" &&
    (runs.length > 0 || !!blogWaitsAt) &&
    runsAreKnown(runs);
  // What is being sent right now. When the server does not name it, it is the
  // post that had a time when the panel opened, and has none any more.
  const isSettled = (platform: string) =>
    [campaign.published_platforms, campaign.failed_platforms, campaign.unknown_result_platforms].some((list) =>
      list?.includes(platform),
    );
  const sending = new Set([
    ...(campaign.publishing_platforms?.length
      ? campaign.publishing_platforms
      : editing && publishJobOpen
        ? hadTime.filter((p) => p !== BLOG && !waitingTime(runs, p) && !isSettled(p))
        : []),
    ...goingOut.filter((p) => !isSettled(p) || waitingTime(runs, p)),
  ]);
  // Per-platform post state (format, validation, media, video activity): the
  // chips read it for the same ready line as the cards.
  const postFormatsQuery = useCampaignPostFormats(campaign.id);
  const legs = postFormatsQuery.data?.posts ?? [];
  const legFor = (platform: string) => legs.find((l) => l.platform === platform);
  /** "Instagram Reel", "Blog". The account stands next to it, never in its place. */
  const labelOf = (platform: string) => destinationLabel(platform, legFor(platform));

  /** Why the panel is gone, and that the typed times are not saved. */
  const closedText = (from: Campaign) => {
    const happened =
      from.status === "approved"
        ? goneText(known, from, labelOf)
        : from.status === "pending_approval" || from.status === "rejected"
          ? "This Campaign changed while you were choosing times."
          : "The posts were sent while you were choosing times.";
    const again = from.status !== "approved" && from.status !== "pending_approval" && from.article_scheduled_at;
    return `${happened} What you typed is not saved.${again ? " Press Change Blog time to try again." : ""}`;
  };

  const [seenEditing, setSeenEditing] = useState(false);
  if (seenEditing !== editing) {
    setSeenEditing(editing);
    // Closed by what the server says now, not by the person: what was typed does not go without a word.
    if (!editing && pageChanged && typedTimes && !isScheduling && !seenBusy) {
      setClosedWith({ text: closedText(given) });
    }
    setScheduledAt(null);
    setOwnTimes({});
    setRefusals({});
    setGoingOut([]);
    setLeftOut([]);
    setChangedElsewhere([]);
    setKnown(editing ? knownTimes(campaign) : NO_TIMES);
    setHadTime(editing ? Object.keys(knownTimes(campaign).times) : []);
    const saved = [...runs.map((run) => run.scheduled_at), blogWaitsAt].filter((at) => at !== null).map((at) => fieldTime(at, now));
    setSeparateTimes(editing && (addTimeFor !== null || new Set(saved).size > 1));
    setTickChoices(editing && addTimeFor?.length === 1 ? { [addTimeFor[0]]: true } : {});
    setAddTimeFor(null);
    setShowSchedulePicker(false);
  } else if (editing && pageChanged) {
    const changed = changedTimes(known, given);
    if (changed.length > 0) takeOver(changed, given);
    // From here on a post that went out by itself is no news.
    else setKnown(knownTimes(given));
    // What is on its way is no choice any more: if it fails, it does not come back by itself.
    const gone = (p: string) => sending.has(p) || !!given.published_platforms?.includes(p);
    if (Object.keys(tickChoices).some(gone)) {
      setTickChoices((prev) => Object.fromEntries(Object.entries(prev).filter(([p]) => !gone(p))));
    }
  }
  // A waiting post stays on offer when its account is no longer connected.
  const offered = editing
    ? [...new Set([...availablePlatforms, ...runs.flatMap((run) => run.platforms ?? []), ...(blogWaitsAt || campaign.with_blog ? [BLOG] : [])])]
    : availablePlatforms;
  // The Blog has no time of its own and goes live with the first post. Only the server knows that.
  const blogFollows = campaign.with_blog === true && runs.length > 0 && !blogWaitsAt && !blogIsLive && !blogLostTime;
  // The publish that runs has what was chosen for the Blog when it started: nothing here changes that.
  const blogMayGo = editing && publishJobOpen && blogFollows;
  const startsTicked = (platform: string) =>
    editing ? !!waitsAt(platform) || (platform === BLOG && blogFollows) : !(platform === BLOG && blogHeldBack);
  const selectedPlatforms = new Set(offered.filter((p) => tickChoices[p] ?? startsTicked(p)));

  // A social platform is never judged before its state loads. A failed
  // refetch keeps the states already loaded.
  const legsLoaded = postFormatsQuery.data !== undefined;
  const legsFailed = !legsLoaded && postFormatsQuery.isError;
  const mediaLookup = usePostMediaLookup(campaign.id);
  // Platforms removed from this Campaign (s20) are never offered, counted or
  // sent. The post states follow an Add or Remove at once; until they load,
  // the Campaign's stored list stands in.
  const excludedPlatforms = new Set(
    legsLoaded
      ? legs.filter((l) => l.included === false).map((l) => l.platform)
      : (campaign.excluded_platforms ?? []),
  );
  // "It is live" from this bar; a post with a card answers there.
  const confirmLive = useConfirmLive({
    campaignId: campaign.id,
    unknownPlatforms: campaign.unknown_result_platforms,
    // The buttons go away: go on from the destination's own line.
    onLeaving: (platform) => {
      const line = document.querySelector<HTMLElement>(`[data-result-line="${platform}"]`);
      const active = document.activeElement;
      if (line && (active === document.body || line.contains(active))) line.focus();
    },
    onChanged: () => {
      void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaign.id) });
      refreshContent(queryClient, { campaignId: campaign.id, articleId: campaign.article_id });
      router.refresh();
    },
  });
  const isUnknown = (platform: string) => confirmLive.unknown.includes(platform);
  /** No answer for its destination, under this name or the other one of WordPress: the server refuses it a new publish. */
  const waitsForAnswer = (platform: string) => confirmLive.unknown.some((p) => isSameDestination(p, platform));
  /** The Campaign knows the post is out, also when the post has no state of its own. */
  const isLive = (platform: string) => !isUnknown(platform) && !!campaign.published_platforms?.includes(platform);
  /** Answered in this bar: a blog destination, or a social account with no card (disconnected). */
  const answersHere = (platform: string) =>
    !SOCIAL_PLATFORMS.has(platform) || (!legFor(platform) && (legsLoaded || legsFailed));
  /**
   * The ready line of a destination; a blog destination is always ready. A
   * social post is never Ready before its state is known.
   */
  const readinessOf = (platform: string): ReadyLine => {
    const leg = legFor(platform);
    // The server refuses to publish it before the person answered.
    if (waitsForAnswer(platform)) return { tone: "not_ready", text: ANSWER_FIRST };
    if (editing && platform !== BLOG && clientHasPlatforms !== null && !availablePlatforms.includes(platform)) {
      return { tone: "not_ready", text: "The account is not connected. Connect it, or untick this post." };
    }
    if (!SOCIAL_PLATFORMS.has(platform)) return { tone: "ready", text: "Ready." };
    if (!leg) {
      return {
        tone: "not_ready",
        text: legsLoaded ? "This post did not load. Refresh the page." : "Checking this post.",
      };
    }
    return readyLine(leg, { media: mediaLookup, hasFeaturedImage: !!campaign.image_url });
  };

  // Results of the campaign's last publish job. When republishing, a platform
  // that already has the post is shown as such. One that failed can get a new
  // time here, next to the Retry on its card.
  const lastJobResults = parseJobResults(campaign.publish_job?.error_details);
  const republishing =
    effectiveStatus === "published" ||
    effectiveStatus === "partially_published" ||
    (effectiveStatus === "failed" && !!campaign.publish_job);
  // After a failure the server takes a schedule or a Retry, and no Publish now.
  const takesPublishNow = effectiveStatus === "approved" || effectiveStatus === "published";
  const reachedPlatforms: string[] = republishing
    ? Object.entries(lastJobResults)
        .filter(([, v]) => REACHED_RESULTS.has(v))
        .map(([k]) => k)
    : [];
  const destinations = offered.filter((p) => !excludedPlatforms.has(p) && !(republishing && waitsForAnswer(p)));
  /** Why a chip cannot be chosen at all, if it cannot. */
  const blockOf = (platform: string): PublishChipState | undefined => {
    if (platform === BLOG && blogWaitsAt && !editing) return "scheduled";
    if (platform === "headless" && blogIsLive) return "reached";
    if (reachedPlatforms.includes(platform) || (platform !== "headless" && isLive(platform))) return "reached";
    if (sending.has(platform)) return "publishing";
    if (platform === BLOG && blogMayGo) return "scheduled";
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
  // The Blog could go out with this publish, and was unticked: the server is told to leave it hidden.
  const blogLeftOut =
    offered.includes("headless") && !blockOf("headless") && !ticked.includes("headless");
  const tickedNotReady = ticked.filter((p) => chipStateOf(p) !== "ready");
  // Publish and Schedule wait until every social chip has been judged.
  const legsPending = !legsLoaded && destinations.some((p) => blockOf(p) === "checking" || blockOf(p) === "unknown");

  // The times in the panel: one for all, or one for each ticked destination.
  const savedTimes = editing ? destinations.filter((p) => !blockOf(p) && waitsAt(p)).map((p) => fieldTime(waitsAt(p), now)) : [];
  const sharedTime = new Set(savedTimes).size === 1 ? savedTimes[0] : undefined;
  const oneTime = scheduledAt ?? sharedTime ?? "";
  // It goes live with the first post, unless it gets a time of its own here.
  const blogGoesAlong = editing && blogFollows && ticked.some((p) => p !== BLOG);
  const timeFor = (platform: string) =>
    ownTimes[platform] ?? (platform === BLOG && blogGoesAlong ? "" : null) ?? scheduledAt ?? (editing ? fieldTime(waitsAt(platform), now) : undefined) ?? oneTime;
  // Its own time has come and the server puts it live within the minute. Untouched, it asks for no time.
  const blogGoesNow =
    editing && separateTimes && !!blogWaitsAt && !isAhead(blogWaitsAt) && ticked.includes(BLOG) && !timeFor(BLOG);

  const blogArticle =
    headlessResult ??
    (campaign.article_id && campaign.article_slug
      ? { articleId: campaign.article_id, slug: campaign.article_slug }
      : null);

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

  useEffect(() => {
    if (closedWith) addToast(closedWith.text, "error");
  }, [closedWith, addToast]);

  // A note that asks for a new time or a publish goes once a post has one, is on its way or is out.
  const settledPosts = [
    ...runs.flatMap((run) => (isAhead(run.scheduled_at) ? (run.platforms ?? []) : [])),
    ...(campaign.published_platforms ?? []).filter(isLive),
    ...sending,
    ...(publishRows ?? []).map((row) => row.platform),
  ];
  const settledKeys = [...new Set(settledPosts)].sort().map((p) => postToastKey(campaign.id, p)).join(" ");
  useEffect(() => {
    if (settledKeys) settleToasts(settledKeys.split(" "));
  }, [settledKeys, settleToasts]);

  // The bar changes under the hands when the times are opened or saved: go on from its first line.
  const scheduleHeadRef = useRef<HTMLDivElement & HTMLHeadingElement>(null);
  // On a phone the list of times opens on request.
  const [allTimes, setAllTimes] = useState(false);
  const timesId = useId();
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (wasEditing.current === editing) return;
    wasEditing.current = editing;
    if (editing || document.activeElement === document.body) scheduleHeadRef.current?.focus({ preventScroll: true });
  }, [editing]);

  // Schedule gives way to its panel, and comes back when that closes: the focus goes along.
  const schedulePanelRef = useRef<HTMLDivElement>(null);
  const scheduleButtonRef = useRef<HTMLButtonElement & HTMLAnchorElement>(null);
  const wasScheduling = useRef(showSchedulePicker);
  useEffect(() => {
    if (wasScheduling.current === showSchedulePicker) return;
    wasScheduling.current = showSchedulePicker;
    if (document.activeElement !== document.body) return;
    (showSchedulePicker ? schedulePanelRef : scheduleButtonRef).current?.focus({ preventScroll: true });
  }, [showSchedulePicker]);

  const rejectBtnRef = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // The GitHub Pages file name comes from the shared Campaign title.
  const blogTitle = campaignListTitle(campaign);

  // Connections decide the destination chips (every bar with chips shares them).
  const showsChips =
    effectiveStatus === "pending_approval" ||
    effectiveStatus === "approved" ||
    republishing;
  useEffect(() => {
    if (showsChips && clientHasPlatforms === null && !connectionsError) {
      fetchAPI<{ items: PlatformConnectionStatus[] }>(`/clients/${campaign.client_id}/connections`)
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
          setAccounts(
            Object.fromEntries(
              items.flatMap((c) => {
                const account = SOCIAL_PLATFORMS.has(c.platform) ? accountLine(c) : null;
                if (!account) return [];
                const isHandle = c.platform === "instagram" || c.platform === "threads";
                return [[c.platform, isHandle ? `@${account.replace(/^@/, "")}` : account]];
              }),
            ),
          );
          const connectedPlatforms = items
            .filter((c) => c.connected && c.platform !== "github_pages")
            // WordPress.com stands in the list as WordPress. Its own name is what the server stores and takes.
            .map((c): string => c.connected_via ?? c.platform)
            .filter((p) => campaign.campaign_type === "social_only" ? !BLOG_ONLY_PLATFORMS.has(p) : true);
          const allDestinations = campaign.campaign_type === "social_only"
            ? connectedPlatforms
            : [...connectedPlatforms, "headless"];
          setAvailablePlatforms(allDestinations);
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

  // The Dashboard and the Content list read ["campaigns"]: refresh them after
  // any status change made here.
  const invalidateCampaignViews = useCallback(() => {
    // Its article may have a new time, or go out.
    refreshContent(queryClient, { campaignId: campaign.id, articleId: campaign.article_id });
  }, [queryClient, campaign.id, campaign.article_id]);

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
        queryKey: postFormatsKey(given.id),
        queryFn: () => campaignsApi.getPostFormats(given.id),
        staleTime: 0,
      })
      .catch(() =>
        queryClient.getQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(given.id)),
      );
    const formatMessages = (postFormats?.posts ?? [])
      .filter((leg) => leg.included !== false && leg.validation?.valid === false)
      .flatMap((leg) => leg.validation?.messages ?? []);
    if (formatMessages.length > 0) {
      addToast(formatMessages.join(" "), "error");
      return;
    }

    const previousStatus = given.status;
    setIsApproving(true);
    onOptimisticStatus?.("approved");
    try {
      // The approved bar loads the connections itself once the status changes.
      const { dropped_platforms: late = [] } = await campaignsApi.approve(given.id);
      if (late.length > 0) {
        const names = late.map((p) => destinationLabel(p, postFormats?.posts.find((l) => l.platform === p)));
        const one = late.length === 1;
        addToast(
          `Approved. ${listNames(names)} did not go out: ${one ? "its" : "their"} time had passed. ${
            one ? "Post it now, or choose a new time." : "Post them now, or choose new times."
          }`,
          "info",
          {
            duration: null,
            about: late.map((p) => postToastKey(given.id, p)),
            ...(one && onGoToPost && SOCIAL_PLATFORMS.has(late[0])
              ? { action: { label: "Go to post", onClick: () => onGoToPost(late[0]) } }
              : {}),
          },
        );
      }
      // The card of a post that was late says why, with its Retry.
      invalidatePublishViews();
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      addToast(err instanceof APIError ? err.message : "Approval failed.", "error");
    } finally {
      setIsApproving(false);
    }
  }, [given, tracker, router, addToast, onOptimisticStatus, onGoToPost, queryClient, invalidateCampaignViews, invalidatePublishViews]);

  const handleRejectConfirm = useCallback(async () => {
    const previousStatus = given.status;
    setIsRejecting(true);
    setShowRejectDialog(false);
    // Waiting saves finish first, so none lands on a rejected Campaign. A
    // refused save does not hold the rejection: the posts are set aside anyway.
    await tracker.flushAll();
    onOptimisticStatus?.("rejected");
    try {
      await campaignsApi.reject(given.id, rejectionReason || undefined);
      setRejectionReason("");
      invalidateCampaignViews();
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      addToast(err instanceof APIError ? err.message : "Rejection failed.", "error");
    } finally {
      setIsRejecting(false);
    }
  }, [given, rejectionReason, router, addToast, onOptimisticStatus, invalidateCampaignViews, tracker]);

  /**
   * What goes out is what is on screen, so waiting saves finish first. False
   * when one failed, or when the edit sent the Campaign back to review.
   */
  const savedFirst = async (): Promise<boolean> => {
    if (!tracker.hasUnsaved()) return true;
    if (!(await tracker.flushAll())) {
      addToast(SAVE_FIRST, "error");
      return false;
    }
    return !isBackInReview?.();
  };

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

  const [savingBeforeRetry, setSavingBeforeRetry] = useState<string | null>(null);
  const retryBlog = async (platform: string, postAgainAnyway = false) => {
    if (savingBeforeRetry) return;
    setSavingBeforeRetry(platform);
    const saved = await savedFirst();
    setSavingBeforeRetry(null);
    if (saved) await blogRetry.retry(platform, postAgainAnyway);
  };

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
    if (!(await savedFirst())) {
      setIsPublishing(false);
      return;
    }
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
        const { job_id } = await campaignsApi.publishNow(campaign.id, connectedSelected, {
          withBlog: !blogLeftOut,
        });
        setActiveJobId(job_id);
        // Story 29.11 (29.3 deferral): refresh the leg states as the publish
        // starts, so the video status line and its polling begin at once.
        invalidatePublishViews();
      } else {
        setIsPublishing(false);
        if (headlessSelected) {
          addToast("Published to the Blog.", "success");
          invalidateCampaignViews();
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

  const handleConfirmGitHubPublish = async () => {
    setIsGitHubPublishing(true);
    if (!(await savedFirst())) {
      setIsGitHubPublishing(false);
      return;
    }
    try {
      const { job_id } = await publishingApi.publishGitHub(campaign.id, {
        mode: publishMode,
        author: authorOverride.trim() || undefined,
        categories: parsedCategories.length > 0 ? parsedCategories : undefined,
        ...(blogLeftOut ? { with_blog: false } : {}),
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
  };

  // Until the accounts are known, the panel would show and send less than there is.
  const accountsReason = connectionsError
    ? "Your connected accounts did not load"
    : clientHasPlatforms === null
      ? "Loading your connected accounts"
      : undefined;
  const nothingSelected = selectedReady.length === 0;
  // Every platform was removed from the Campaign: nothing is left to publish.
  const noneIncluded = availablePlatforms.length > 0 && destinations.length === 0 && excludedPlatforms.size > 0;
  // The one reason Publish now and Schedule cannot run now, if any.
  const readinessBlockedReason = accountsReason ?? (noneIncluded
    ? NONE_INCLUDED_REASON
    : legsPending
      ? legsFailed
        ? "Readiness did not load"
        : "Checking which posts are ready"
      : tickedNotReady.length > 0
        ? notReadyReason(tickedNotReady.length)
        : nothingSelected
          ? CHOOSE_A_POST
          : undefined);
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

  // "Save times" for several, "Save time" for one.
  const savesSeveral = separateTimes && ticked.length > 1;
  const saveLabel = savesSeveral ? "Save times" : "Save time";

  /** The panel's times as the server takes them, posts of the same minute together. */
  const chosenTimes = () => {
    const isoOf = (platform: string) => {
      const typed = separateTimes ? timeFor(platform) : oneTime;
      const saved = editing ? waitsAt(platform) : null;
      // A time nobody touched keeps its seconds.
      return (saved && fieldTime(saved, now) === typed ? asUtcDate(saved) : new Date(typed)).toISOString();
    };
    const wanted: ScheduleRunInput[] = [];
    // Always the explicit list of ready platforms: an omitted list would run
    // every connected platform, including the ones the backend skips.
    for (const platform of selectedReady.filter((p) => p !== BLOG)) {
      const at = isoOf(platform);
      const together = wanted.find((run) => isSameMinute(run.scheduled_at, at));
      if (together) together.platforms.push(platform);
      else wanted.push({ scheduled_at: at, platforms: [platform] });
    }
    wanted.sort((x, y) => x.scheduled_at.localeCompare(y.scheduled_at));
    const hasBlogTime = selectedReady.includes(BLOG) && !blogGoesNow && !(blogGoesAlong && !(separateTimes && ownTimes[BLOG]));
    const blogAt = hasBlogTime ? isoOf(BLOG) : null;
    // A Blog with a time of its own never goes live along with the first post.
    const blogTime = blogAt ?? (blogLeftOut ? null : blogWaitsAt);
    return {
      wanted,
      blogAt,
      withBlog: !blogLeftOut && (!blogTime || wanted.length === 0 || isSameMinute(blogTime, wanted[0].scheduled_at)),
    };
  };

  const closeSchedulePanel = () => {
    setShowSchedulePicker(false);
    setShowRepublishControls(false);
    onEditingScheduleChange?.(false);
    invalidateCampaignViews();
    router.refresh();
  };

  /** Something is different from what the panel shows: read it again, and keep what was typed. */
  const readAgain = () => {
    invalidatePublishViews();
    invalidateCampaignViews();
    router.refresh();
  };

  /** These posts are on their way: their rows go, and the panel says that the rest is not saved yet. */
  const leaveOut = (platforms: string[]) => {
    setGoingOut((prev) => [...new Set([...prev, ...platforms.filter((p) => p !== BLOG)])]);
    setLeftOut(platforms);
    setTickChoices((prev) => Object.fromEntries(Object.entries(prev).filter(([p]) => !platforms.includes(p))));
    readAgain();
  };

  const handleScheduleFailure = (err: unknown) => {
    if (isPlanBlockedError(err)) {
      showUpgradePrompt(err.message);
      return;
    }
    const byPost = err instanceof APIError ? refusalsByPost(err) : {};
    const named = Object.keys(byPost);
    if (named.length > 0 && err instanceof APIError && err.code === "PUBLISH_IN_PROGRESS") {
      leaveOut(named);
      return;
    }
    if (named.length > 0) {
      setRefusals(byPost);
      if (err instanceof APIError && err.status === 409) readAgain();
      requestAnimationFrame(() =>
        document.querySelector<HTMLElement>(`[data-schedule-row="${named[0]}"]`)?.focus(),
      );
      return;
    }
    const outdated =
      err instanceof APIError &&
      (err.status === 404 || err.status === 409 || OUTDATED_CODES.has(err.code));
    if (editing && outdated && onScheduleRefused) {
      onScheduleRefused(err);
      return;
    }
    addToast(
      err instanceof APIError ? err.message : editing ? "The times could not be changed. Try again." : "Scheduling failed.",
      "error",
    );
    // Refused for what is true now: show that.
    if (outdated) closeSchedulePanel();
  };

  const handleConfirmSchedule = async () => {
    setIsScheduling(true);
    if (!(await savedFirst())) {
      setIsScheduling(false);
      return;
    }
    setRefusals({});
    setLeftOut([]);
    const { wanted, blogAt, withBlog } = chosenTimes();
    const posts = wanted.flatMap((run) => run.platforms);
    try {
      // Social first: the page shows that schedule, so a Blog failure after
      // it still leaves the page consistent.
      if (wanted.length === 1) {
        const [{ scheduled_at, platforms }] = wanted;
        await campaignsApi.schedule(campaign.id, scheduled_at, platforms, { withBlog });
      } else if (wanted.length > 1) {
        await campaignsApi.scheduleRuns(campaign.id, wanted, { withBlog });
      }
      // What was out stays out, and the Campaign waits again for the rest.
      if (wanted.length > 0 && effectiveStatus !== "approved") onOptimisticStatus?.("approved");
      const oneTimeOnly = wanted.length <= 1 && (wanted.length === 0 || !blogAt || isSameMinute(blogAt, wanted[0].scheduled_at));
      if (oneTimeOnly && wanted.length === 1) {
        const what = posts.length === 1 ? platformName(posts[0]) : `${posts.length} platforms`;
        addToast(`Scheduled ${what} for ${formatScheduledDetail(wanted[0].scheduled_at)}.`, "success");
      }
      if (blogAt) {
        try {
          // The Campaign takes a Blog time only when it is approved or published; the article always does.
          if (wanted.length === 0 && !takesPublishNow && campaign.article_id) {
            await articlesApi.schedule(campaign.article_id, blogAt);
          } else {
            await campaignsApi.publishHeadless(campaign.id, blogAt);
          }
          if (oneTimeOnly) addToast(`Blog article scheduled for ${formatScheduledDetail(blogAt)}.`, "success");
        } catch (err) {
          if (wanted.length === 0) throw err;
          // Its time is the time of the first post, and it goes live with that post anyway.
          if (withBlog && !(err instanceof APIError && NO_BLOG_CODES.has(err.code))) {
            addToast(`The Blog goes live with ${posts.length === 1 ? "the post" : wanted.length === 1 ? "the posts" : "the first post"}.`, "info");
          } else {
            addToast("Posts scheduled. The Blog article could not be scheduled.", "error");
          }
          closeSchedulePanel();
          return;
        }
      }
      if (!oneTimeOnly) {
        const first = [wanted[0].scheduled_at, ...(blogAt ? [blogAt] : [])].sort()[0];
        addToast(`Scheduled. The first one goes out ${formatScheduledDetail(first)}.`, "success");
      }
      closeSchedulePanel();
    } catch (err) {
      handleScheduleFailure(err);
    } finally {
      setIsScheduling(false);
    }
  };

  /** "Change time": the posts first, then the Blog, each only when it changed. */
  const saveChangedTimes = async () => {
    const { wanted, blogAt: blogTyped, withBlog } = chosenTimes();
    const posts = new Map(wanted.flatMap((run) => run.platforms.map((p) => [p, run.scheduled_at] as const)));
    // The panel can have been open for long: never write over what somebody else saved since.
    let fresh: Campaign;
    try {
      fresh = await campaignsApi.get(campaign.id);
    } catch (err) {
      handleScheduleFailure(err);
      return;
    }
    if (fresh.status !== "approved") {
      handleScheduleFailure(
        // The posts are out and the Blog still waits: its own form is the place to go on.
        fresh.article_scheduled_at && typedTimes
          ? new APIError(closedText(fresh), TIMES_GONE, 409)
          : new APIError("This Campaign changed meanwhile, so its times cannot change now.", "NOT_SCHEDULED", 409),
      );
      return;
    }
    // Nothing waits any more: the panel has nothing to stand on, and closes with the reason.
    if (scheduleRuns(fresh).length === 0 && !fresh.article_scheduled_at) {
      handleScheduleFailure(
        new APIError(`${goneText(known, fresh, labelOf)} Nothing of yours is saved.`, TIMES_GONE, 409),
      );
      return;
    }
    const changed = changedTimes(known, fresh);
    if (changed.length > 0) {
      setNewer(fresh);
      takeOver(changed, fresh);
      readAgain();
      return;
    }
    const blogLive = fresh.article_status === "published";
    const blogChosen = !blockOf(BLOG) && tickChoices[BLOG] !== undefined && tickChoices[BLOG] !== startsTicked(BLOG);
    const blogTouched = blogChosen || (!!blogTyped && !isSameMinute(blogTyped, waitsAt(BLOG)));
    const late = [...posts.keys()].filter(
      (p) => fresh.publishing_platforms?.includes(p) || fresh.published_platforms?.includes(p),
    );
    // The post being sent now may take the Blog along, whatever is chosen for it here.
    if (blogTouched && !blogLive && !fresh.article_scheduled_at && fresh.with_blog && isBeingSent(fresh)) late.push(BLOG);
    if (late.length > 0) {
      setNewer(fresh);
      leaveOut(late);
      return;
    }
    // It went live since the last look: it takes no time any more.
    const blogAt = blogLive ? null : blogTyped;

    const runsNow = scheduleRuns(fresh);
    // Without the posts that were removed from the Campaign: "all connected platforms" leaves them out too.
    const waiting = destinations.filter((p) => p !== BLOG && !blockOf(p) && waitingTime(runsNow, p));
    const samePosts = waiting.length === posts.size && waiting.every((p) => posts.has(p));
    // The server keeps what was chosen for the Blog, unless the person chose again or it has a time of its own.
    let blogWas = blogLive ? null : (fresh.article_scheduled_at ?? null);
    const sentWithBlog = !blogLive && (blogChosen || blogAt || blogWas) ? withBlog : undefined;
    const postsChanged =
      !samePosts ||
      waiting.some((p) => !isSameMinute(waitingTime(runsNow, p), posts.get(p))) ||
      (blogFollows && blogChosen && blogLeftOut);
    // The server moves a Blog along with the post it shared a minute with: it gets its own time back.
    const movedAlong = postsChanged && runsNow.some((run) => isSameMinute(run.scheduled_at, blogWas));
    const blogMoves = !!blogAt && (movedAlong || !isSameMinute(blogAt, blogWas));
    const blogLoses = !blogAt && !!blogWas && blogLeftOut && !!campaign.article_id;
    if (!postsChanged && !blogMoves && !blogLoses) {
      if (blogLive && blogTouched) {
        addToast(`${BLOG_IS_LIVE} Nothing of yours is saved.`, "error");
        closeSchedulePanel();
        return;
      }
      addToast("Nothing to save.", "info");
      onEditingScheduleChange?.(false);
      return;
    }

    const hadBlogTime = !!blogWas;
    let saved: "nothing" | "posts" | "cancelled" = "nothing";
    let stillSending = false;
    try {
      let status: string = fresh.status;
      if (postsChanged) {
        if (runsNow.length === 0) {
          await campaignsApi.scheduleRuns(campaign.id, wanted, { withBlog: withBlog && !blogLive });
        } else if (wanted.length === 0) {
          // Only the Blog stays: this takes its time away too, so it gets it again below.
          const cancelled = await campaignsApi.cancelSchedule(campaign.id);
          status = cancelled.status;
          stillSending = !!cancelled.publishing;
          blogWas = null;
        } else if (samePosts && wanted.length === 1 && !blogChosen && runsNow.some((run) => run.platforms?.length === 0)) {
          // "All connected platforms" stays that: only the time moves.
          await campaignsApi.reschedule(campaign.id, wanted[0].scheduled_at);
        } else {
          await campaignsApi.scheduleRuns(campaign.id, wanted, {
            ...(sentWithBlog === undefined ? {} : { withBlog: sentWithBlog }),
            replace: true,
          });
        }
        saved = wanted.length === 0 ? "cancelled" : "posts";
      }
      if (blogAt && (blogMoves || saved === "cancelled")) {
        if (status === "approved" || !campaign.article_id) await campaignsApi.publishHeadless(campaign.id, blogAt);
        else await articlesApi.schedule(campaign.article_id, blogAt);
      } else if (blogLoses && blogWas && campaign.article_id) {
        await articlesApi.unschedule(campaign.article_id);
      }
      if (stillSending) {
        addToast(
          `A post is being sent now and cannot be stopped. The other posts are unscheduled${blogLive ? `. ${BLOG_IS_LIVE}` : ", and the Blog keeps its time."}`,
          "info",
        );
      } else if (blogLive && blogTouched) {
        addToast(`${saved === "cancelled" ? "The posts are unscheduled." : "The post times are saved."} ${BLOG_IS_LIVE}`, "info");
      } else {
        addToast(savesSeveral ? "Times saved." : "Time saved.", "success");
      }
      closeSchedulePanel();
    } catch (err) {
      if (saved === "nothing") {
        handleScheduleFailure(err);
        return;
      }
      if (err instanceof APIError && err.code === "ALREADY_PUBLISHED") {
        addToast(`${saved === "cancelled" ? "The posts are unscheduled." : "The post times are saved."} ${BLOG_IS_LIVE}`, "info");
      } else if (saved === "cancelled") {
        addToast(
          `${stillSending ? "A post is being sent now and cannot be stopped. The other posts" : "The posts"} are unscheduled. ` +
            `${hadBlogTime ? "The Blog lost its time too" : "The time of the Blog is not saved"}. Choose it again.`,
          "error",
        );
      } else if (blogAt && sentWithBlog && !(err instanceof APIError && NO_BLOG_CODES.has(err.code))) {
        addToast(`Time saved. The Blog goes live with the ${wanted.length > 1 ? "first post" : posts.size > 1 ? "posts" : "post"}.`, "success");
      } else {
        const next = new Set([...wanted.map((run) => run.scheduled_at), ...(blogWas ? [blogWas] : [])]).size > 1;
        addToast(
          `The post times are saved. The Blog time is not. Press ${next ? "Change times" : "Change time"} to try again.`,
          "error",
        );
      }
      closeSchedulePanel();
    }
  };

  const handleChangeSchedule = async () => {
    setIsScheduling(true);
    setRefusals({});
    setLeftOut([]);
    setChangedElsewhere([]);
    try {
      if (!(await savedFirst())) return;
      await saveChangedTimes();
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
                ? Object.values(parseJobResults(job.error_details)).includes("outcome_unknown")
                  ? "Some posts may already be live. Check them, then choose It is live or Post again anyway."
                  : "Some platforms failed to publish. Retry them from their posts."
                : "Publish failed.",
              "error",
              {
                about: resultRows
                  .filter((r) => r.status === "failed")
                  .map((r) => postToastKey(campaign.id, r.platform)),
              },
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

  const clearRefusal = (platform: string) =>
    setRefusals((prev) => Object.fromEntries(Object.entries(prev).filter(([p]) => p !== platform)));

  const togglePlatform = (platform: string) => {
    const ticked = !selectedPlatforms.has(platform);
    setTickChoices((prev) => ({ ...prev, [platform]: ticked }));
    clearRefusal(platform);
  };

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
  /** "Go to Instagram post", when that post is on the page and editable, or waits for an answer. */
  const goToPostOf = (platform: string): PublishChipData["goToPost"] =>
    onGoToPost && (editablePostSections?.includes(platform) || (isUnknown(platform) && !!legFor(platform)))
      ? { label: `Go to ${platformName(platform)} post`, onClick: () => onGoToPost(platform) }
      : undefined;

  /** One chip per destination still in this publish (kit 6.3). */
  const chips: PublishChipData[] = destinations.map((platform) => {
    const state = chipStateOf(platform);
    return {
      platform,
      label: labelOf(platform),
      account: accounts[platform],
      state,
      stateText:
        state === "publishing"
          ? (activityText(legFor(platform)) ?? undefined)
          : platform === BLOG && blogMayGo
            ? "May go live with the post being sent now"
            : undefined,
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
        account: accounts[row.platform],
        state: ROW_CHIP_STATE[status],
        stateText:
          status === "publishing"
            ? (activityText(leg) ?? undefined)
            : status === "published" && row.reason
              ? `Published, ${row.reason.charAt(0).toLowerCase()}${row.reason.slice(1)}`
              : row.unanswered && status === "failed"
                ? MAY_BE_LIVE
                : undefined,
        reason: status === "failed" || status === "skipped" ? (row.reason ?? undefined) : undefined,
        thumb: thumbOf(row.platform),
        goToPost: status === "failed" ? goToPostOf(row.platform) : undefined,
        extra:
          status !== "published" ? undefined : row.platform === "headless" ? (
            blogArticle ? (
              <Link
                href={`/articles/${blogArticle.articleId}`}
                className="text-sm text-ink underline underline-offset-4 hover:no-underline"
              >
                View in Blog
              </Link>
            ) : undefined
          ) : (
            <ViewLiveLink
              href={leg?.permalink}
              storyPostedAt={leg?.post_format === "story" ? leg.published_at : undefined}
              platformName={platformName(row.platform)}
              className="text-sm"
            />
          ),
      };
    });

  /**
   * Where a published, partly published or failed Campaign went (s23): one
   * line per platform, "Instagram Reel: Published Thu 18 Jun, 9:02 AM. View
   * live" or "LinkedIn Post: Failed". Social posts read their post state;
   * the Blog and the blog platforms read the last publish job.
   */
  const lineLabel = (text: string) => <span className="font-medium text-ink">{`${text}:`}</span>;
  const display = campaignDisplayStatus({ ...campaign, article_scheduled_at: null });
  /** The two answers for a destination with no card, or "Published." once the person gave one. */
  const answerNode = (platform: string) => (
    <>
      {lineLabel(destinationLabel(platform, legFor(platform)))}{" "}
      {isUnknown(platform) ? (
        <>
          <span className="font-medium text-ink">{MAY_BE_LIVE}.</span>
          <UnknownResultLine
            platform={platform}
            platformName={platformName(platform)}
            clientId={campaign.client_id}
            statusKey={display.key}
            attemptCount={campaign.publish_job?.attempt_count}
            removed={excludedPlatforms.has(platform)}
            waits={postWaits(runs, platform)}
            confirming={!!confirmLive.confirming[platform]}
            retrying={savingBeforeRetry ? { ...blogRetry.retrying, [savingBeforeRetry]: true } : blogRetry.retrying}
            onConfirm={() => void confirmLive.confirm(platform)}
            onPostAgain={(to) => void retryBlog(to, true)}
          />
        </>
      ) : (
        "Published."
      )}
    </>
  );
  /** Destinations whose answer is, or was just, given in this bar. */
  const answeredHere = [...confirmLive.unknown, ...confirmLive.confirmed].filter(answersHere);

  /** Out or failed while other posts still wait: what waits, the Blog too, is listed by its time. */
  const whileOthersWait = effectiveStatus === "approved";
  const sendingLine = (platform: string): PlatformLine => {
    const activity = activityText(legFor(platform));
    return {
      key: platform,
      node: (
        <>
          {lineLabel(destinationLabel(platform, legFor(platform)))} {`Publishing now${activity ? `, ${activity.toLowerCase()}` : ""}.`}
        </>
      ),
    };
  };
  /** Its answers stand in the list: open it there. */
  const briefAnswer = (platform: string): PlatformLine["brief"] => ({
    node: (
      <>
        {lineLabel(destinationLabel(platform, legFor(platform)))} <span className="font-medium text-ink">{MAY_BE_LIVE}.</span>
      </>
    ),
    link: (
      <button
        type="button"
        onClick={() => {
          setAllTimes(true);
          requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-result-line="${platform}"]`)?.focus());
        }}
        className={LINE_LINK}
      >
        <span>Check it</span>
        <span className="sr-only">{`, ${SOCIAL_PLATFORMS.has(platform) ? `the ${platformName(platform)} post` : platformName(platform)}`}</span>
      </button>
    ),
  });
  const platformLines = (): PlatformLine[] => {
    const lines: PlatformLine[] = [];
    // The newest job is then one that still waits: the Campaign itself says what happened.
    const results = whileOthersWait
      ? {
          ...Object.fromEntries((campaign.failed_platforms ?? []).map((p) => [p, "failed"])),
          ...Object.fromEntries((campaign.published_platforms ?? []).map((p) => [p, "success"])),
        }
      : lastJobResults;
    // The card says why it failed and has the Retry; for an unknown result it has the two answers.
    const failedNode = (platform: string, label: string): Omit<PlatformLine, "key"> => {
      const goTo = goToPostOf(platform);
      const unknown = isUnknown(platform);
      return {
        failed: !unknown,
        unknown,
        node: unknown ? (
          <>
            {lineLabel(label)} <span className="font-medium text-ink">{MAY_BE_LIVE}.</span>
          </>
        ) : (
          <span className="text-danger">
            <span className="font-medium">{`${label}:`}</span> Failed.
          </span>
        ),
        link: goTo ? (
          <button
            type="button"
            onClick={() => {
              // On a phone the open list would lie over the post it leads to.
              setAllTimes(false);
              goTo.onClick();
            }}
            className={LINE_LINK}
          >
            {unknown ? (
              <>
                <span>Check it</span>
                <span className="sr-only">{`, the ${platformName(platform)} post`}</span>
              </>
            ) : (
              <>
                <span>See what happened</span> <span className="sr-only">{`to the ${platformName(platform)} post`}</span>
              </>
            )}
          </button>
        ) : undefined,
      };
    };
    // A failed blog destination: "Retry WordPress" and its attempt line.
    const blogFailedNode = (platform: string) => {
      const job = campaign.publish_job;
      const canRetry =
        !!job && (effectiveStatus === "failed" || effectiveStatus === "partially_published" || whileOthersWait);
      // A job that still waits says nothing about how often this one was tried.
      const attempts = job?.status === "scheduled" ? null : (job?.attempt_count ?? 0);
      const running = isPublishJobOpen(job);
      const name = platformName(platform);
      const attemptText = canRetry && attempts !== null ? retryAttemptText(attempts, running, lastJobResults[platform]) : null;
      return (
        <>
          <span className="text-danger">
            <span className="font-medium">{`${name}:`}</span> Failed.
          </span>
          {retryOffered(attempts ?? 0, canRetry, running) ? (
            <>
              {" "}
              <Button
                variant="secondary"
                size="sm"
                iconStart={RefreshCw}
                loading={!!blogRetry.retrying[platform] || savingBeforeRetry === platform}
                loadingLabel={`Retrying ${name}`}
                onClick={() => void retryBlog(platform)}
              >
                {`Retry ${name}`}
              </Button>
            </>
          ) : null}
          {attemptText ? <span className="mt-1 block text-xs text-graphite">{attemptText}</span> : null}
        </>
      );
    };
    for (const leg of legs) {
      const unknown = isUnknown(leg.platform);
      if (!unknown && (leg.included === false || excludedPlatforms.has(leg.platform))) continue;
      // A failed post with a new time is listed at that time.
      if (whileOthersWait && !unknown && waitsAt(leg.platform)) continue;
      if (sending.has(leg.platform) && leg.status !== "published" && !isLive(leg.platform)) {
        lines.push(sendingLine(leg.platform));
        continue;
      }
      // Older posts may not carry their status: the job result says it too.
      const published =
        !unknown &&
        (leg.status === "published" || isLive(leg.platform) || REACHED_RESULTS.has(results[leg.platform] ?? ""));
      const failed =
        !published &&
        (unknown ||
          leg.status === "failed" ||
          !!leg.publish_error ||
          results[leg.platform] === "failed" ||
          !!campaign.failed_platforms?.includes(leg.platform));
      if (!published && !failed) continue;
      const label = destinationLabel(leg.platform, leg);
      if (!published) {
        lines.push({ key: leg.platform, ...failedNode(leg.platform, label) });
        continue;
      }
      const at = localTime(leg.published_at);
      lines.push({
        key: leg.platform,
        node: (
          <>
            {lineLabel(label)} {at ? `Published ${at}.` : "Published."}
          </>
        ),
        link: (
          <ViewLiveLink
            href={leg.permalink}
            storyPostedAt={leg.post_format === "story" ? leg.published_at : undefined}
            platformName={platformName(leg.platform)}
          />
        ),
      });
    }
    // A site of its own has no card and no state: only the publish says that it is on its way.
    for (const platform of sending) {
      if (!legFor(platform) && !isLive(platform)) lines.push(sendingLine(platform));
    }
    for (const [platform, result] of Object.entries(results)) {
      if (sending.has(platform) && !isLive(platform)) continue;
      if (answeredHere.includes(platform)) continue;
      if (whileOthersWait && waitsAt(platform)) continue;
      if (NON_PLATFORM_RESULT_KEYS.has(platform) || excludedPlatforms.has(platform)) continue;
      // A social post with a state reads it above.
      if (SOCIAL_PLATFORMS.has(platform) && legFor(platform)) continue;
      if (platform === "headless" && blogArticle) continue;
      const reached = REACHED_RESULTS.has(result) || isLive(platform);
      const label = destinationLabel(platform, legFor(platform));
      lines.push({
        key: platform,
        ...(reached
          ? { node: <>{lineLabel(label)} Published.</> }
          : BLOG_RETRY_PLATFORMS.has(platform)
            ? { node: blogFailedNode(platform), failed: true }
            : failedNode(platform, label)),
      });
    }
    // Also when the unknown result is on an older publish job.
    for (const platform of answeredHere) {
      lines.push({ key: platform, node: answerNode(platform), brief: isUnknown(platform) ? briefAnswer(platform) : undefined });
    }
    if (blogArticle && (!whileOthersWait || blogIsLive)) {
      const blogAt = localTime(blogWaitsAt);
      const blogState = !blogWaitsAt
        ? null
        : !isAhead(blogWaitsAt)
          ? `Was due${blogAt ? ` ${blogAt}` : ""} and has not gone out yet.`
          : blogAt
            ? `Scheduled for ${blogAt}.`
            : "Scheduled.";
      const isHidden = !headlessResult && campaign.article_status === "hidden";
      lines.push({
        key: "headless",
        node: (
          <>
            {lineLabel("Blog")} {blogState ?? (isHidden ? "Hidden." : "Published.")}
          </>
        ),
        link: (
          <Link href={`/articles/${blogArticle.articleId}`} className={LINE_LINK}>
            View in Blog
          </Link>
        ),
      });
    }
    return lines;
  };

  /** The same answers under a bar that lists no results: Needs review, Approved and Scheduled. */
  const answersPanel =
    answeredHere.length > 0 ? (
      <ul
        aria-label="Posts to check"
        className="space-y-3 border-t border-border px-6 py-3 text-sm text-graphite max-md:max-h-[40dvh] max-md:overflow-y-auto max-md:px-4"
      >
        {answeredHere.map((platform) => (
          <li key={platform} data-result-line={platform} tabIndex={-1}>
            {answerNode(platform)}
          </li>
        ))}
      </ul>
    ) : null;

  const renderConnectionsError = () => (
    <p className="flex flex-wrap items-center gap-2 text-sm text-danger" role="alert">
      Couldn&apos;t load your connected accounts.
      <Button variant="quiet" size="sm" iconStart={RefreshCw} onClick={() => setConnectionsError(false)}>
        Retry
      </Button>
    </p>
  );

  const renderLegsError = () => (
    <p className="flex flex-wrap items-center gap-2 text-sm text-danger" role="alert">
      Couldn&apos;t check which posts are ready.
      <Button variant="quiet" size="sm" iconStart={RefreshCw} onClick={() => void postFormatsQuery.refetch()}>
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

  /** The Blog chip starts unticked: say why, and what to do. */
  const blogHeldNote =
    blogHeldBack && blogLeftOut && !isPublishing ? (
      <p role="status" className="text-sm text-ink">
        The Blog was unscheduled, so it stays hidden.{" "}
        {effectiveStatus === "pending_approval" ? "You can include it after you approve." : "Tick Blog to include it."}
      </p>
    ) : null;

  /** The server takes a publish to GitHub only from an approved Campaign. */
  const offersGitHub = githubPublishReady && effectiveStatus === "approved";

  /** The lines under the chips: why the bar cannot publish yet. */
  const renderPublishNotes = () => (
    <>
      {connectionsError && renderConnectionsError()}
      {legsFailed && renderLegsError()}
      {!hasSocialDestination && availablePlatforms.includes("headless") && (
        <p className="text-sm text-graphite">
          No social accounts connected yet.{" "}
          <Link href={connectLink} className="text-ink underline underline-offset-4 hover:no-underline">
            Connect a platform
          </Link>
        </p>
      )}
      {blogHeldNote}
      {blogLeftOut && !blogHeldBack && !isPublishing && (ticked.length > 0 || offersGitHub) && (
        <p role="status" className="text-sm text-ink">
          The Blog is not ticked, so the article stays hidden.
        </p>
      )}
    </>
  );

  /** The Blog's own time, when only the Blog is scheduled. */
  const blogWaitsLine = blogWaitsAt ? (
    <p className="text-sm text-ink">
      {!isAhead(blogWaitsAt)
        ? `The Blog was due${hydrated ? ` ${localTime(blogWaitsAt)}` : ""} and has not gone out yet. We keep trying.`
        : hydrated
          ? `Blog scheduled for ${localTime(blogWaitsAt)}.`
          : "Blog scheduled."}
    </p>
  ) : null;
  // Nothing here to publish or schedule: the Blog, already scheduled, is the
  // only destination.
  const onlyBlogScheduled = destinations.length > 0 && destinations.every((p) => blockOf(p) === "scheduled");
  const calendarLink = (
    <Link
      href="/calendar"
      className="inline-flex items-center self-start text-sm text-graphite underline underline-offset-4 hover:text-ink max-md:min-h-11"
    >
      View in calendar
    </Link>
  );

  /** Publish to GitHub (approved), Schedule and Publish now (approved and republish bars). */
  const renderPublishActions = (mode: "approved" | "republish") =>
    // The open panel has its own two buttons; Cancel brings these back.
    showSchedulePicker ? undefined : (
    <>
      {offersGitHub && (
        <Button
          variant="secondary"
          iconStart={GitBranch}
          onClick={() => setShowGitHubPanel((v) => !v)}
          disabled={isPublishing || isGitHubPublishing}
          disabledReason={planBlocked ?? undefined}
        >
          Publish to GitHub
        </Button>
      )}
      {onlyBlogScheduled ? null : (
        <>
          <Button
            ref={scheduleButtonRef}
            variant={takesPublishNow ? "secondary" : "primary"}
            disabledReason={publishBlockedReason ?? (publishJobOpen ? "A publish is still running" : undefined)}
            onClick={() => {
              if (mode === "republish") {
                setScheduledAt(null);
                setOwnTimes({});
                setSeparateTimes(false);
              }
              setShowGitHubPanel(false);
              setLeftOut([]);
              setShowSchedulePicker(true);
            }}
          >
            Schedule
          </Button>
          {takesPublishNow ? (
            <Button
              loading={isPublishing}
              loadingLabel="Publishing"
              disabledReason={isPublishing ? undefined : publishBlockedReason}
              disabled={isGitHubPublishing}
              onClick={() => void handlePublishNow()}
            >
              Publish now
            </Button>
          ) : null}
        </>
      )}
    </>
  );

  /** "X Post, LinkedIn Post", with the Blog when it has the same time. */
  const groupNames = (group: TimeGroup, others = false) => {
    const posts =
      group.scope === "named"
        ? group.platforms.map(labelOf)
        : group.scope === "all"
          ? [others ? "All other connected platforms" : "All connected platforms"]
          : ["Posts"];
    return [...posts, ...(group.blog ? ["Blog"] : [])].join(", ");
  };

  // Nothing else waits: the server takes new times for posts only once this one is out.
  const waitForPublish =
    publishJobOpen && runs.length === 0 && ticked.some((p) => p !== BLOG)
      ? "A post is going out now. Wait until it is done"
      : // To unschedule every post takes the time of the Blog away too.
        blogGoesNow && ticked.every((p) => p === BLOG)
        ? "The Blog goes live any moment. Wait until it is out"
        : undefined;

  // After a failure the server puts a Blog that has no article yet live only next to a post.
  const blogNeedsPost =
    !takesPublishNow && !campaign.article_id && selectedReady.length === 1 && selectedReady[0] === BLOG
      ? "Tick a post too. Here the Blog can only go out with one"
      : undefined;

  const renderSchedulePicker = () => {
    if (!showSchedulePicker && !editing) return null;
    const rows = ticked.map((platform) => ({
      platform,
      label: labelOf(platform),
      account: accounts[platform],
      value: timeFor(platform),
      whenEmpty:
        platform === BLOG && blogGoesAlong
          ? "Goes live with the first post. Choose a time to give it its own."
          : platform === BLOG && blogGoesNow
            ? timeState(blogWaitsAt, now) === "late"
              ? `Was due ${localTime(blogWaitsAt)} and has not gone out yet. We keep trying.`
              : "Goes live any moment"
            : undefined,
      error: refusals[platform],
    }));
    // A refusal of a post that has no row (one time for all, or it went out meanwhile).
    const elsewhere = Object.entries(refusals)
      .filter(([p]) => !separateTimes || !ticked.includes(p))
      .map(([p, text]) => (text.includes(platformName(p)) ? text : `${labelOf(p)}: ${text}`));
    // What the last press of the button found out. Nothing was sent then.
    const postsOnTheirWay = leftOut.filter((p) => p !== BLOG && !isLive(p));
    const found = [
      postsOnTheirWay.length > 0 ? goingOutText(postsOnTheirWay.map(labelOf)) : null,
      publishedText(leftOut.filter(isLive)),
      leftOut.includes(BLOG) ? "The Blog may go live with the post being sent now." : null,
      changedElsewhere.length > 0
        ? `The times were changed somewhere else. ${changedText([...changedElsewhere], campaign, labelOf)}`
        : null,
      leftOut.length > 0
        ? `Nothing is saved yet. Press ${editing ? saveLabel : "the button"} to ${editing ? "save" : "schedule"} the rest.`
        : changedElsewhere.length > 0 && (typedTimes || Object.keys(tickChoices).length > 0)
          ? `Nothing of yours is saved yet. Press ${saveLabel} to use the ${savesSeveral ? "times" : "time"} above.`
          : null,
    ].filter(Boolean);
    return (
      <div
        id={SCHEDULE_PANEL_ID}
        ref={editing ? undefined : schedulePanelRef}
        role={editing ? undefined : "group"}
        aria-label={editing ? undefined : "Schedule"}
        tabIndex={editing ? undefined : -1}
        className="focus:outline-none"
      >
        <SchedulePicker
          value={oneTime}
          onChange={(value) => {
            setScheduledAt(value);
            setOwnTimes({});
            setRefusals({});
          }}
          disabled={scheduleBusy}
          onConfirm={editing ? handleChangeSchedule : handleConfirmSchedule}
          onCancel={() => (editing ? onEditingScheduleChange?.(false) : setShowSchedulePicker(false))}
          confirmLabel={editing ? saveLabel : scheduleConfirmLabel}
          loadingLabel={editing ? (savesSeveral ? "Saving times" : "Saving time") : undefined}
          isSubmitting={isScheduling}
          blocked={editing ? (readinessBlockedReason ?? waitForPublish) : (publishBlockedReason ?? blogNeedsPost)}
          error={[...new Set([...elsewhere, ...found])].join(" ") || undefined}
          separate={{
            on: separateTimes,
            rows,
            onToggle: (on) => {
              if (!on) {
                // The rows keep their times, for when they come back.
                const times = Object.fromEntries(rows.map((row) => [row.platform, row.value]));
                setOwnTimes((prev) => ({ ...prev, ...times }));
                if (!oneTime) setScheduledAt(Object.values(times).filter(Boolean).sort()[0] ?? null);
              }
              setSeparateTimes(on);
            },
            onRowChange: (platform, value) => {
              setSeparateTimes(true);
              setOwnTimes((prev) => ({ ...prev, [platform]: value }));
              clearRefusal(platform);
            },
          }}
        />
      </div>
    );
  };

  const renderGitHubPanel = () =>
    showGitHubPanel && !githubResult ? (
      <GitHubPanel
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
        // A commit publishes the Campaign, and a ticked Blog goes live with it. A pull request does not.
        blogNote={
          publishMode === "commit" && ticked.includes("headless")
            ? "The article also goes live in your Blog. Untick Blog to keep it hidden."
            : null
        }
        onConfirm={handleConfirmGitHubPublish}
        onCancel={() => setShowGitHubPanel(false)}
      />
    ) : null;

  const headlessLink = blogArticle ? (
    <Link href={`/articles/${blogArticle.articleId}`} className="inline-flex items-center self-start text-sm text-graphite underline underline-offset-4 hover:text-ink max-md:min-h-11">
      View in Blog ({blogArticle.slug})
    </Link>
  ) : null;

  // Post-approved state
  if (effectiveStatus === "approved") {
    // Scheduled posts take the bar's controls away. With only the Blog
    // scheduled, the posts keep them.
    const postsAt = campaign.scheduled_at ?? null;

    // Change the times: the same panel as Schedule, for everything not out yet.
    if (editing) {
      const losing = destinations.filter((p) => waitsAt(p) && !blockOf(p) && !ticked.includes(p));
      const blogNote = blogLeftOut && !losing.includes(BLOG);
      // The page cannot tell whether it goes live with the first post: it does not pretend to know.
      const blogUnsaid =
        blogNote && !blogHeldBack && !!campaign.blog_html && runs.length > 0 && (campaign.with_blog ?? null) === null;
      return (
        <PublishBar
          chips={chips}
          chipsLabel="What goes out"
          selected={selectedPlatforms}
          onToggleChip={togglePlatform}
          chipsLocked={isScheduling || scheduleBusy}
          summary={
            <div className="flex flex-col gap-1">
              <h2 ref={scheduleHeadRef} tabIndex={-1} className="text-sm font-medium text-ink focus:outline-none">
                {changeLabel}
              </h2>
              <p className="text-sm text-graphite">Tick everything that should go out, and choose when.</p>
              {connectionsError && renderConnectionsError()}
              {legsFailed && renderLegsError()}
              {losing.length > 0 && (
                <p role="status" className="text-sm text-ink">
                  {losesTimeText(losing.map(labelOf))}
                </p>
              )}
              {blogNote && blogHeldBack ? blogHeldNote : null}
              {blogLeftOut && blogFollows ? (
                <p role="status" className="text-sm text-ink">
                  The Blog does not go live with the posts any more. It stays hidden.
                </p>
              ) : null}
              {blogUnsaid ? (
                <p className="text-sm text-graphite">The Blog keeps its current setting. Tick it to give it its own time.</p>
              ) : null}
            </div>
          }
        >
          {renderSchedulePicker()}
          {answersPanel}
        </PublishBar>
      );
    }

    if (postsAt) {
      // "Change time" and "Unschedule" sit in the page header (s24).
      const groups = timeGroups(runs, blogWaitsAt);
      const known = runsAreKnown(runs);
      // A stored platform that is no longer ready is skipped at run time.
      const scheduledNeeds = legsLoaded
        ? (runs.some((run) => run.platforms?.length === 0) ? availablePlatforms : runs.flatMap((run) => run.platforms ?? []))
            .filter((p) => SOCIAL_PLATFORMS.has(p) && !excludedPlatforms.has(p) && !blockOf(p))
            .filter((p) => readinessOf(p).tone !== "ready")
        : [];
      const outOrFailed = platformLines();
      // Included, and still without a time: named here, so it is never forgotten.
      const noTime =
        // Without the server's word nobody knows which post is being sent now.
        known && legsLoaded && !(publishJobOpen && !campaign.publishing_platforms?.length)
          ? destinations.filter(
              (p) =>
                !waitsAt(p) &&
                !blockOf(p) &&
                !isUnknown(p) &&
                !campaign.failed_platforms?.includes(p) &&
                // Unknown means it may go live with the first post.
                (p !== BLOG || (!!campaign.blog_html && (campaign.with_blog === false || blogLostTime))),
            )
          : [];
      const [first] = groups;
      // The first post that still goes out takes the Blog along; not while one is being sent, which may be that one.
      const blogWith = blogFollows && !publishJobOpen ? first : undefined;
      const timeOf = (group: TimeGroup) => {
        const text = !hydrated
          ? "Scheduled."
          : isAhead(group.at)
            ? `Scheduled for ${localTime(group.at)}.`
            : `Was due ${localTime(group.at)} and has not gone out yet.`;
        return group === blogWith
          ? `${text} The Blog goes live with ${group.scope === "named" && group.platforms.length === 1 ? "it" : "them"}.`
          : text;
      };
      const others = outOrFailed.length > 0;
      // The bar stays for hours or days: on a phone it says the next step, and lists the rest on request.
      const folds = outOrFailed.length + groups.length > 2;
      // What needs the person stays in sight, also while the list is closed.
      const needsYou = outOrFailed.flatMap((line) =>
        line.failed || line.unknown ? [line] : line.brief ? [{ key: line.key, ...line.brief }] : [],
      );
      const counts = [
        { n: (campaign.published_platforms ?? []).filter((p) => !isUnknown(p)).length + (blogIsLive ? 1 : 0), text: "published" },
        { n: [...sending].filter((p) => !isLive(p)).length, text: "publishing now" },
      ]
        .filter(({ n }) => n > 0)
        .map(({ n, text }) => `${n} ${text}`);
      return (
        <PublishBar
          summary={
            <div ref={scheduleHeadRef} tabIndex={-1} className="flex flex-col gap-1 focus:outline-none max-md:w-full">
              {folds ? (
                <div className="text-sm text-ink md:hidden" data-next-time="">
                  {counts.length > 0 ? <p>{`${counts.join(", ")}.`}</p> : null}
                  {needsYou.map((line) => (
                    <div key={line.key} className={TIME_LINE}>
                      <span>{line.node}</span>
                      {line.link ? <span className={LINE_END}>{line.link}</span> : null}
                    </div>
                  ))}
                  <p>
                    {!hydrated
                      ? "Scheduled."
                      : isAhead(first.at)
                        ? `Goes out next: ${groupNames(first, others)}, ${localTime(first.at)}.`
                        : `${groupNames(first, others)}: was due ${localTime(first.at)} and has not gone out yet.`}
                  </p>
                  <div className="flex items-center justify-between gap-4">
                    <DisclosureButton open={allTimes} onOpenChange={setAllTimes} controls={timesId} className="-ml-2 text-ink">
                      All times
                    </DisclosureButton>
                    {calendarLink}
                  </div>
                </div>
              ) : null}
              <div id={timesId} className={cn("flex flex-col gap-1", folds && !allTimes && "max-md:hidden")}>
                <ul
                  aria-label="What goes out when"
                  // The bar covers the page: many lines scroll inside it on a phone.
                  className="w-fit text-sm text-graphite max-md:max-h-[40dvh] max-md:w-full max-md:overflow-y-auto"
                >
                  {outOrFailed.map((line) => (
                    <li
                      key={line.key}
                      data-result-line={line.key}
                      tabIndex={-1}
                      className={cn(TIME_LINE, folds && (line.failed || line.unknown) && "max-md:hidden")}
                    >
                      <span>{line.node}</span>
                      {line.link ? <span className={LINE_END}>{line.link}</span> : null}
                    </li>
                  ))}
                  {groups.map((group) => (
                    <li key={group.at} data-schedule-time="" className={TIME_LINE}>
                      <span>
                        {lineLabel(groupNames(group, others))} {timeOf(group)}
                      </span>
                    </li>
                  ))}
                </ul>
                {hydrated ? <p className="text-xs text-graphite">{timeZoneText()}</p> : null}
              </div>
              {noTime.length > 0 && onEditingScheduleChange ? (
                <p className="text-sm text-graphite">
                  {`No time yet: ${noTime.map(labelOf).join(", ")}.`}{" "}
                  <button
                    type="button"
                    onClick={() => {
                      // Next to one post it is a clear choice; next to several the person ticks.
                      setAddTimeFor(noTime);
                      onEditingScheduleChange(true);
                    }}
                    // A finger's height without pulling the lines of the sentence apart.
                    className="text-ink underline underline-offset-4 hover:no-underline max-md:-my-3 max-md:min-h-11"
                  >
                    Add a time
                  </button>
                </p>
              ) : null}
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
                            className="text-ink underline underline-offset-4 hover:no-underline max-md:min-h-11"
                          >
                            {`Go to ${platformName(p)} post`}
                          </button>
                        </>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
              {folds ? <div className="max-md:hidden">{calendarLink}</div> : calendarLink}
            </div>
          }
        />
      );
    }

    // A publish that this page did not start: the last posts are on their way, and nothing can be chosen until they are out.
    if (publishJobOpen && !publishRows) {
      const lines = platformLines();
      return (
        <PublishBar
          summary={
            <div ref={scheduleHeadRef} tabIndex={-1} className="flex flex-col gap-1 focus:outline-none max-md:w-full">
              {sending.size === 0 ? <p className="text-sm text-ink">Publishing now.</p> : null}
              {lines.length > 0 ? (
                <ul
                  aria-label="What goes out when"
                  className="w-fit text-sm text-graphite max-md:max-h-[40dvh] max-md:w-full max-md:overflow-y-auto"
                >
                  {lines.map((line) => (
                    <li key={line.key} data-result-line={line.key} tabIndex={-1} className={TIME_LINE}>
                      <span>{line.node}</span>
                      {line.link ? <span className={LINE_END}>{line.link}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : null}
              {blogWaitsLine}
              {blogWaitsLine ? calendarLink : null}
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
              {blogWaitsLine}
              {blogWaitsLine ? (
                <div className="flex flex-wrap gap-x-4">
                  {headlessLink}
                  {calendarLink}
                </div>
              ) : (
                headlessLink
              )}
            </div>
          )
        }
        actions={
          publishRows ? (isPublishing ? undefined : backToOptions) : noDestinations ? (
            <Button href={connectLink}>Connect a platform</Button>
          ) : loadingDestinations ? undefined : (
            onlyBlogScheduled && !offersGitHub ? undefined : renderPublishActions("approved")
          )
        }
      >
        {answersPanel}
        {renderSchedulePicker()}
        {renderGitHubPanel()}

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
  // (s23). A failed post retries from its card, or gets a new time here.
  const renderPlatformSummary = () => {
    const lines = platformLines();
    if (lines.length > 0) {
      return (
        <ul
          aria-label="Where this Campaign went"
          // The bar covers the page: many lines scroll inside it on a phone.
          className="space-y-1 text-sm text-graphite max-md:max-h-[50dvh] max-md:overflow-y-auto"
        >
          {lines.map((line) => (
            <li key={line.key} data-result-line={line.key} tabIndex={-1}>
              {line.node} {line.link}
            </li>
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
          {localTime(campaign.updated_at)}
        </span>
      </p>
    );
  };

  if (republishing) {
    const runningHere = !!publishRows && isPublishing;
    const moreLabel = effectiveStatus === "failed" ? "Choose a new time" : "Publish to more platforms";
    // Every post may be live: the two answers come first, and nothing is left to schedule.
    const nothingLeft = effectiveStatus === "failed" && onlyUnknownResults(campaign);
    return (
      <PublishBar
        summary={renderPlatformSummary()}
        actions={nothingLeft ? undefined : (
          <Button
            variant="quiet"
            size="sm"
            aria-expanded={showRepublishControls}
            onClick={() => {
              // The options open with every chip as it starts.
              setTickChoices({});
              setShowSchedulePicker(false);
              setShowRepublishControls((v) => !v);
            }}
          >
            {showRepublishControls ? "Hide publish options" : moreLabel}
          </Button>
        )}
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
                <p className="text-sm text-graphite">{moreLabel}</p>
                {renderPublishNotes()}
                {noneIncluded && <p className="text-sm text-danger">{NONE_INCLUDED_REASON}</p>}
                {headlessLink}
              </div>
            }
            actions={onlyBlogScheduled ? undefined : renderPublishActions("republish")}
          >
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

  // A Campaign whose writing failed has no bar.
  if (effectiveStatus === "failed") return null;

  // Pending approval state. Approve waits for the autosaves to finish.
  const savingChanges = saveSummary.unsaved && saveSummary.status !== "error";
  const approveBlockedReason = jobIsActive
    ? undefined
    : (planBlocked ??
      (savingChanges
        ? "Saving changes"
        : saveSummary.status === "error"
          ? SAVE_FIRST
          : undefined));
  return (
    <>
      <PublishBar
        chips={clientHasPlatforms === null ? [] : chips}
        selected={selectedPlatforms}
        // The choice matters only after approval: here the chips are a record.
        chipsLocked
        summary={
          connectionsError || legsFailed ? (
            <div className="flex flex-col gap-1">{renderPublishNotes()}</div>
          ) : (
            (blogHeldNote ?? undefined)
          )
        }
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
      >
        {answersPanel}
      </PublishBar>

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
