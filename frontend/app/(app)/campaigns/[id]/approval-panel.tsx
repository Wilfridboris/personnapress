"use client";

import { isPublishJobOpen } from "@/lib/publishJob";
import { useState, useRef, useCallback, useEffect, useMemo, RefObject } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { GitBranch, Database, Loader2, CheckCircle2, XCircle, RefreshCw, Check } from "lucide-react";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { campaignsApi, clientsApi, jobsApi, publishingApi, fetchAPI, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Modal } from "@/components/ui/Modal";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { cn } from "@/lib/utils";
import type { Campaign, CampaignStatus, CampaignPostFormatState } from "@/lib/types";
import type { BlogEditorHandle } from "@/components/campaigns/BlogEditor";
import type { SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";
import { overLimit, HARD_LIMITS } from "@/lib/platformLimits";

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
    facebook_page: "Facebook Page",
    threads: "Threads",
  };
  return MAP[platform] ?? platform;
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
  facebook_page: "Facebook Page",
  threads: "Threads",
  headless: "Headless Blog",
};

function DestinationChip({
  platform,
  selected,
  onToggle,
  disabled,
  disabledReason,
  label: labelOverride,
}: {
  platform: string;
  selected: boolean;
  onToggle: () => void;
  disabled?: boolean;
  disabledReason?: string;
  label?: string;
}) {
  const label = labelOverride ?? PLATFORM_LABEL_MAP[platform] ?? platform;
  return (
    <button
      type="button"
      onClick={onToggle}
      disabled={disabled}
      aria-pressed={selected}
      title={disabled && disabledReason ? disabledReason : undefined}
      aria-label={disabled && disabledReason ? `${label}: ${disabledReason}` : undefined}
      className={cn(
        "inline-flex items-center gap-1.5 px-3 py-1.5 max-md:min-h-[44px] text-sm border transition-colors duration-150",
        "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        selected
          ? "bg-highlighter border-ink shadow-[2px_2px_0px_#111111] text-ink font-medium"
          : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
      )}
    >
      {selected && <Check className="size-3" aria-hidden="true" />}
      <PlatformIcon platform={platform} className="size-3.5" color={selected ? "brand" : "mono"} aria-hidden="true" />
      {label}
    </button>
  );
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
          {new Intl.DateTimeFormat("en-US", {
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
}

export function ApprovalPanel({ campaign, blogEditorRef, socialEditorsRef, onOptimisticStatus, jobIsActive = false }: ApprovalPanelProps) {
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
  const [githubPublishReady, setGithubPublishReady] = useState(false);
  const [showSchedulePicker, setShowSchedulePicker] = useState(false);
  const [scheduledAt, setScheduledAt] = useState<string>("");
  const [isScheduling, setIsScheduling] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [showReschedulePicker, setShowReschedulePicker] = useState(false);
  const [rescheduleAt, setRescheduleAt] = useState<string>("");
  const [isRescheduling, setIsRescheduling] = useState(false);
  const [showRepublishControls, setShowRepublishControls] = useState(false);
  const [publishedPlatforms, setPublishedPlatforms] = useState<string[]>([]);
  const [availablePlatforms, setAvailablePlatforms] = useState<string[]>([]);
  const [selectedPlatforms, setSelectedPlatforms] = useState<Set<string>>(new Set());
  const [platformLabels, setPlatformLabels] = useState<Record<string, string>>({});

  // Headless blog publish state
  const [isHeadlessPublishing, setIsHeadlessPublishing] = useState(false);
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

  const effectiveStatus = campaign.status;

  const blogTitle = useMemo(() => {
    if (campaign.blog_html) {
      if (typeof document === "undefined") return "Untitled";
      const tmp = document.createElement("div");
      tmp.innerHTML = campaign.blog_html;
      return tmp.querySelector("h1")?.textContent?.trim() || "Untitled";
    }
    if (campaign.x_post) {
      const first = campaign.x_post.trim().split(/[\n.!?]/)[0].trim();
      return first.length > 60 ? first.slice(0, 57) + "..." : first;
    }
    return "Social post";
  }, [campaign.blog_html, campaign.x_post]);

  useEffect(() => {
    if (effectiveStatus === "approved" && clientHasPlatforms === null) {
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
          setSelectedPlatforms(new Set(allDestinations));
        })
        .catch(() => {
          setClientHasPlatforms(false);
          setGithubPublishReady(false);
          const fallback = campaign.campaign_type === "social_only" ? [] : ["headless"];
          setAvailablePlatforms(fallback);
          setSelectedPlatforms(new Set(fallback));
        });
    }
  }, [effectiveStatus, campaign.client_id, campaign.campaign_type, clientHasPlatforms]);

  useEffect(() => {
    if (effectiveStatus === "published" && clientHasPlatforms === null) {
      fetchAPI<{ items: Array<{ platform: string; connected: boolean; account_identifier?: string; github_detection?: { detected_framework: string; publish_path?: string } | null; direct_commit_default?: boolean }> }>(`/clients/${campaign.client_id}/connections`)
        .then((connections) => {
          const items = connections?.items ?? [];
          // Read actual published platforms from the job results.
          // Falls back to connected-platform list for campaigns published before this fix
          // (when error_details was null on success).
          const jobDetails = (() => {
            try { const p = JSON.parse(campaign.publish_job?.error_details ?? "{}"); return (p && typeof p === "object" && !Array.isArray(p)) ? p : {}; } catch { return {}; }
          })();
          const actualPublished = (Object.entries(jobDetails) as [string, string][])
            .filter(([, v]) => v === "success" || v === "already_published")
            .map(([p]) => platformLabel(p));
          setPublishedPlatforms(actualPublished);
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
          const igConn2 = items.find((c) => c.platform === "instagram" && c.connected);
          if (igConn2?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, instagram: `@${igConn2.account_identifier}` }));
          }
          const fbConn2 = items.find((c) => c.platform === "facebook_page" && c.connected);
          if (fbConn2?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, facebook_page: fbConn2.account_identifier! }));
          }
          const thConn2 = items.find((c) => c.platform === "threads" && c.connected);
          if (thConn2?.account_identifier) {
            setPlatformLabels((prev) => ({ ...prev, threads: `@${thConn2.account_identifier}` }));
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
          setClientHasPlatforms(false);
          const fallback = campaign.campaign_type === "social_only" ? [] : ["headless"];
          setAvailablePlatforms(fallback);
          setSelectedPlatforms(new Set(fallback));
        });
    }
  }, [effectiveStatus, campaign.client_id, campaign.campaign_type, clientHasPlatforms]);

  // Reset selectedPlatforms to all-selected when republish panel opens
  useEffect(() => {
    if (showRepublishControls) {
      setSelectedPlatforms(new Set(availablePlatforms));
    }
  }, [showRepublishControls, availablePlatforms]);

  const handleApprove = useCallback(async () => {
    // Block approval if any leg fails pre-publish format validation (Story 27.8).
    // Read the cached post-formats query; the rules are derived by the backend
    // authority and consumed here, never re-derived in TypeScript. Publish is
    // the true hard gate, so this is a UX fast-fail, not the only guard.
    const postFormats = queryClient.getQueryData<{ posts: CampaignPostFormatState[] }>(
      postFormatsKey(campaign.id),
    );
    const formatMessages = (postFormats?.posts ?? [])
      .filter((leg) => leg.validation?.valid === false)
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
      for (const [field, platform, label] of socialPlatformMap) {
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
      const result = await campaignsApi.approve(campaign.id);
      try {
        const connections = await fetchAPI<{ items: unknown[] }>(`/clients/${result.client_id ?? campaign.client_id}/connections`);
        setClientHasPlatforms((connections?.items?.length ?? 0) > 0);
      } catch {
        setClientHasPlatforms(false);
      }
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      if (editsPatched) router.refresh();
      addToast(err instanceof APIError ? err.message : "Approval failed.", "error");
    } finally {
      setIsApproving(false);
    }
  }, [campaign, blogEditorRef, socialEditorsRef, router, addToast, onOptimisticStatus, queryClient]);

  const handleRejectConfirm = useCallback(async () => {
    const previousStatus = campaign.status;
    setIsRejecting(true);
    setShowRejectDialog(false);
    onOptimisticStatus?.("rejected");
    try {
      await campaignsApi.reject(campaign.id, rejectionReason || undefined);
      setRejectionReason("");
      router.refresh();
    } catch (err) {
      onOptimisticStatus?.(previousStatus);
      addToast(err instanceof APIError ? err.message : "Rejection failed.", "error");
    } finally {
      setIsRejecting(false);
    }
  }, [campaign, rejectionReason, router, addToast, onOptimisticStatus]);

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

  const handlePublishNow = useCallback(async () => {
    setIsPublishing(true);
    const connectedSelected = [...selectedPlatforms].filter((p) => p !== "headless");
    const headlessSelected = selectedPlatforms.has("headless");
    try {
      if (headlessSelected) {
        const result = await campaignsApi.publishHeadless(campaign.id);
        setHeadlessResult({ articleId: result.article_id, slug: result.slug });
      }
      if (connectedSelected.length > 0) {
        const { job_id } = await campaignsApi.publishNow(campaign.id, connectedSelected);
        setActiveJobId(job_id);
        // Story 29.11 (29.3 deferral): refresh the leg states as the publish
        // starts, so the video status line and its polling begin at once.
        invalidatePublishViews();
      } else {
        setIsPublishing(false);
        if (headlessSelected) {
          addToast("Published to Headless Blog.", "success");
          router.push("/dashboard");
        }
      }
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Publish failed.", "error");
      }
      setIsPublishing(false);
    }
  }, [campaign.id, selectedPlatforms, availablePlatforms, router, addToast, showUpgradePrompt, invalidatePublishViews]);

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

  const nothingSelected = selectedPlatforms.size === 0;
  const allPlatformsSelected =
    availablePlatforms.length > 0 && availablePlatforms.every((p) => selectedPlatforms.has(p));
  const approvedSubLabel = allPlatformsSelected
    ? "Publishes to all platforms"
    : `Publishes to ${selectedPlatforms.size} selected platform(s)`;
  const republishSubLabel = allPlatformsSelected
    ? "Publishes to platforms not yet reached"
    : `Publishes to ${selectedPlatforms.size} selected platform(s) not yet reached`;

  const handleConfirmSchedule = useCallback(async () => {
    setIsScheduling(true);
    const connectedSelected = [...selectedPlatforms].filter((p) => p !== "headless");
    const headlessSelected = selectedPlatforms.has("headless");
    const connectedPlatformCount = availablePlatforms.filter((p) => p !== "headless").length;
    try {
      const isoAt = new Date(scheduledAt).toISOString();
      if (headlessSelected) {
        await campaignsApi.publishHeadless(campaign.id, isoAt);
        addToast(
          `Headless Blog scheduled for ${new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" }).format(new Date(scheduledAt))}.`,
          "success",
        );
      }
      if (connectedSelected.length > 0) {
        const filterPlatforms = connectedSelected.length < connectedPlatformCount ? connectedSelected : undefined;
        await campaignsApi.schedule(
          campaign.id,
          isoAt,
          ...(filterPlatforms !== undefined ? [filterPlatforms] : []),
        );
      }
      router.push("/calendar");
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else {
        addToast(err instanceof APIError ? err.message : "Scheduling failed.", "error");
      }
    } finally {
      setIsScheduling(false);
    }
  }, [campaign.id, scheduledAt, selectedPlatforms, availablePlatforms, router, addToast, showUpgradePrompt]);

  const handleHeadlessPublish = useCallback(async () => {
    setIsHeadlessPublishing(true);
    try {
      const result = await campaignsApi.publishHeadless(campaign.id);
      setHeadlessResult({ articleId: result.article_id, slug: result.slug });
      router.refresh();
    } catch (err) {
      if (err instanceof APIError && err.code === "TRIAL_EXPIRED") {
        showUpgradePrompt(err.message);
      } else if (err instanceof APIError && err.code === "INVALID_STATUS_TRANSITION") {
        addToast(err.message, "error");
      } else {
        addToast(err instanceof APIError ? err.message : "Headless publish failed.", "error");
      }
    } finally {
      setIsHeadlessPublishing(false);
    }
  }, [campaign.id, router, addToast, showUpgradePrompt]);

  const handleCancelSchedule = useCallback(async () => {
    try {
      await campaignsApi.cancelSchedule(campaign.id);
      router.refresh();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Could not cancel schedule.", "error");
    } finally {
      setIsCancelling(false);
    }
  }, [campaign.id, router, addToast]);

  const handleConfirmReschedule = useCallback(async () => {
    setIsRescheduling(true);
    try {
      const isoAt = new Date(rescheduleAt).toISOString();
      await campaignsApi.reschedule(campaign.id, isoAt);
      setShowReschedulePicker(false);
      router.refresh();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Rescheduling failed.", "error");
    } finally {
      setIsRescheduling(false);
    }
  }, [campaign.id, rescheduleAt, router, addToast]);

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
        if (job.status === "complete") {
          clearInterval(interval);
          setIsPublishing(false);
          setActiveJobId(null);
          setClientHasPlatforms(null);
          const jobResults = (() => { try { return JSON.parse(job.error_details ?? "{}"); } catch { return {}; } })();
          const resultValues = Object.values(jobResults) as string[];
          const nonSkippedValues = resultValues.filter((v) => v !== "skipped" && v !== "success_text_only");
          const allAlready = nonSkippedValues.length > 0 && nonSkippedValues.every((v) => v === "already_published");
          const skipped = (Object.entries(jobResults) as [string, string][])
            .filter(([, v]) => v === "skipped")
            .map(([k]) => platformLabel(k));
          // FN-7: the readiness verdict and the media pool reflect the new state.
          invalidatePublishViews();
          const baseMsg = allAlready ? "Already published to all connected platforms." : "Published successfully.";
          const toastMsg = skipped.length > 0
            ? `${baseMsg} ${skipped.join(", ")} skipped - no content or image for that platform.`
            : baseMsg;
          addToast(toastMsg, "success");
          if ((jobResults as Record<string, string>)["x"] === "success_text_only") {
            addToast("X post published, image could not be attached.", "info");
          }
          router.push("/dashboard");
        } else if (job.status === "failed") {
          clearInterval(interval);
          setIsPublishing(false);
          setActiveJobId(null);
          addToast(
            job.error_details
              ? "Some platforms failed to publish. Check the retry panel."
              : "Publish failed.",
            "error",
          );
          invalidatePublishViews();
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

  // Post-approved state
  if (effectiveStatus === "approved") {
    const isScheduled = campaign.scheduled_at != null;

    if (isScheduled) {
      return (
        <div className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
          <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
            <p className="text-sm text-graphite">
              <span className="font-medium text-ink">Scheduled</span>
              {" "}
              <span>
                {new Intl.DateTimeFormat("en-US", {
                  weekday: "long",
                  month: "long",
                  day: "numeric",
                  year: "numeric",
                  hour: "numeric",
                  minute: "2-digit",
                  timeZoneName: "short",
                }).format(new Date(
                  campaign.scheduled_at!.endsWith("Z") || campaign.scheduled_at!.includes("+")
                    ? campaign.scheduled_at!
                    : campaign.scheduled_at! + "Z"
                ))}
              </span>
            </p>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => {
                  const willOpen = !showReschedulePicker;
                  setShowReschedulePicker((v) => !v);
                  if (willOpen) {
                    const raw = campaign.scheduled_at!;
                    const iso = raw.endsWith("Z") || raw.includes("+") ? raw : raw + "Z";
                    setRescheduleAt(getLocalDateTimeString(new Date(iso)));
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
      <div className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
        {/* Main action row */}
        <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-3">
            <p className="font-mono text-xs text-graphite uppercase tracking-wider">
              Campaign approved
            </p>
            {hasPrOpen && <StatusBadge status="pr_open" />}
          </div>
          {clientHasPlatforms === null ? (
            <div className="flex items-center gap-2">
              <div className="h-8 w-24 bg-border animate-pulse" />
              <div className="h-8 w-20 bg-border animate-pulse" />
            </div>
          ) : clientHasPlatforms === false ? (
            <div className="flex items-center gap-4 flex-wrap">
              <p className="text-sm text-ink">Connect a platform to publish. Your campaign is approved and ready.</p>
              <Link
                href={`/clients/${campaign.client_id}/connections`}
                className="inline-flex items-center px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                Connect a platform
              </Link>
            </div>
          ) : (
            <div className="flex flex-col gap-3 w-full">
              {/* Destination chip row */}
              {availablePlatforms.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {availablePlatforms.map((p) => (
                    <DestinationChip
                      key={p}
                      platform={p}
                      selected={selectedPlatforms.has(p)}
                      onToggle={() =>
                        setSelectedPlatforms((prev) => {
                          const next = new Set(prev);
                          next.has(p) ? next.delete(p) : next.add(p);
                          return next;
                        })
                      }
                      disabled={isPublishing || isGitHubPublishing || (p === "instagram" && !campaign.image_url) || (p === "threads" && !((campaign.threads_post || campaign.x_post) || "").trim()) || (p === "facebook_page" && !((campaign.facebook_post || campaign.linkedin_post) || "").trim())}
                      disabledReason={
                        p === "instagram" && !campaign.image_url
                          ? "Requires a featured image"
                          : p === "threads" && !((campaign.threads_post || campaign.x_post) || "").trim()
                          ? "Requires a Threads or X post"
                          : p === "facebook_page" && !((campaign.facebook_post || campaign.linkedin_post) || "").trim()
                          ? "Requires a Facebook or LinkedIn post"
                          : undefined
                      }
                      label={platformLabels[p]}
                    />
                  ))}
                </div>
              )}
              {availablePlatforms.includes("instagram") && !campaign.image_url && (
                <p className="font-mono text-xs text-graphite">
                  Instagram requires a featured image. Generate or upload one first.
                </p>
              )}
              {selectedPlatforms.has("instagram") && campaign.image_url && (
                <p className="font-mono text-xs text-graphite">
                  {Math.min((campaign.instagram_caption ?? campaign.linkedin_post ?? "").length, 2200)}/2200 chars (Instagram caption)
                </p>
              )}
              {availablePlatforms.includes("facebook_page") && !((campaign.facebook_post || campaign.linkedin_post) || "").trim() && (
                <p className="font-mono text-xs text-graphite">
                  Facebook Page requires a Facebook or LinkedIn post to be generated.
                </p>
              )}
              {availablePlatforms.includes("threads") && !((campaign.threads_post || campaign.x_post) || "").trim() && (
                <p className="font-mono text-xs text-graphite">
                  Threads requires a Threads or X post to be generated.
                </p>
              )}
              {nothingSelected && (
                <p className="font-mono text-xs text-danger" role="alert">
                  Select at least one destination to publish.
                </p>
              )}
              {/* Action row */}
              <div className="flex items-center gap-3 flex-wrap">
                {githubPublishReady && (
                  <button
                    type="button"
                    onClick={() => setShowGitHubPanel((v) => !v)}
                    disabled={isPublishing || isGitHubPublishing}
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
                  onClick={() => setShowSchedulePicker((v) => !v)}
                  disabled={nothingSelected || publishJobOpen}
                  className="inline-flex items-center px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  Schedule
                </button>
                <div className="flex flex-col gap-1">
                  <button
                    type="button"
                    onClick={handlePublishNow}
                    disabled={isPublishing || isGitHubPublishing || nothingSelected}
                    className={cn(
                      "inline-flex items-center gap-2 px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent",
                      "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all",
                      "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                      "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none",
                    )}
                  >
                    {isPublishing ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
                    {isPublishing ? "Publishing..." : "Publish now"}
                  </button>
                  {!nothingSelected && <p className="font-mono text-xs text-graphite">{approvedSubLabel}</p>}
                </div>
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
          )}
        </div>

        {/* Schedule picker */}
        {showSchedulePicker && (
          <SchedulePicker
            value={scheduledAt}
            onChange={setScheduledAt}
            onConfirm={handleConfirmSchedule}
            onCancel={() => setShowSchedulePicker(false)}
            confirmLabel="Confirm schedule"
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

  // Published state
  if (effectiveStatus === "published") {
    const publishedLine = publishedPlatforms.length > 0
      ? `Published to ${publishedPlatforms.join(", ")}`
      : "Published";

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
      <div className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border pb-[env(safe-area-inset-bottom)]">
        <div className="px-6 py-4 flex items-center justify-between gap-3 flex-wrap">
          <p className="text-sm text-graphite">
            <span className="font-medium text-ink">{publishedLine}</span>
            {" "}
            <span>
              {new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" }).format(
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

        {showRepublishControls && (
          <div className="px-6 pb-4 pt-0 border-t border-border">
            <p className="font-mono text-xs text-graphite uppercase tracking-wider mb-3 pt-3">
              Publish to additional platforms
            </p>
            <div className="flex flex-col gap-3">
              {/* Destination chip row */}
              {availablePlatforms.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {availablePlatforms.map((p) => (
                    <DestinationChip
                      key={p}
                      platform={p}
                      selected={selectedPlatforms.has(p)}
                      onToggle={() =>
                        setSelectedPlatforms((prev) => {
                          const next = new Set(prev);
                          next.has(p) ? next.delete(p) : next.add(p);
                          return next;
                        })
                      }
                      disabled={isPublishing || isGitHubPublishing || (p === "instagram" && !campaign.image_url) || (p === "threads" && !((campaign.threads_post || campaign.x_post) || "").trim()) || (p === "facebook_page" && !((campaign.facebook_post || campaign.linkedin_post) || "").trim())}
                      disabledReason={
                        p === "instagram" && !campaign.image_url
                          ? "Requires a featured image"
                          : p === "threads" && !((campaign.threads_post || campaign.x_post) || "").trim()
                          ? "Requires a Threads or X post"
                          : p === "facebook_page" && !((campaign.facebook_post || campaign.linkedin_post) || "").trim()
                          ? "Requires a Facebook or LinkedIn post"
                          : undefined
                      }
                      label={platformLabels[p]}
                    />
                  ))}
                </div>
              )}
              {availablePlatforms.includes("instagram") && !campaign.image_url && (
                <p className="font-mono text-xs text-graphite">
                  Instagram requires a featured image. Generate or upload one first.
                </p>
              )}
              {selectedPlatforms.has("instagram") && campaign.image_url && (
                <p className="font-mono text-xs text-graphite">
                  {Math.min((campaign.instagram_caption ?? campaign.linkedin_post ?? "").length, 2200)}/2200 chars (Instagram caption)
                </p>
              )}
              {availablePlatforms.includes("facebook_page") && !((campaign.facebook_post || campaign.linkedin_post) || "").trim() && (
                <p className="font-mono text-xs text-graphite">
                  Facebook Page requires a Facebook or LinkedIn post to be generated.
                </p>
              )}
              {availablePlatforms.includes("threads") && !((campaign.threads_post || campaign.x_post) || "").trim() && (
                <p className="font-mono text-xs text-graphite">
                  Threads requires a Threads or X post to be generated.
                </p>
              )}
              {nothingSelected && (
                <p className="font-mono text-xs text-danger" role="alert">
                  Select at least one destination to publish.
                </p>
              )}
              {/* Action row */}
              <div className="flex items-center gap-3 flex-wrap">
                {githubPublishReady && (
                  <button
                    type="button"
                    onClick={() => { setGithubResult(null); setShowGitHubPanel((v) => !v); }}
                    className="inline-flex items-center gap-2 px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none"
                  >
                    <GitBranch className="size-4" aria-hidden="true" />
                    Publish to GitHub
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => { setScheduledAt(""); setShowSchedulePicker((v) => !v); }}
                  disabled={nothingSelected || publishJobOpen}
                  className="inline-flex items-center px-5 py-2.5 border border-ink text-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-none disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  Schedule
                </button>
                <div className="flex flex-col gap-1">
                  <button
                    type="button"
                    onClick={handlePublishNow}
                    disabled={isPublishing || isGitHubPublishing || nothingSelected}
                    className={cn(
                      "inline-flex items-center gap-2 px-5 py-2.5 bg-ink text-paper text-sm font-medium border border-transparent",
                      "shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink transition-all",
                      "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                      "disabled:opacity-50 disabled:cursor-not-allowed disabled:shadow-none",
                    )}
                  >
                    {isPublishing ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
                    {isPublishing ? "Publishing..." : "Publish now"}
                  </button>
                  {!nothingSelected && <p className="font-mono text-xs text-graphite">{republishSubLabel}</p>}
                </div>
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
                  confirmLabel="Confirm schedule"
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
      <div className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border px-6 py-4 pb-[calc(1rem+env(safe-area-inset-bottom))] flex items-center justify-between gap-3 flex-wrap">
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
          Regenerate from same Brain Dump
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
      <div className="fixed bottom-0 left-0 md:left-14 lg:left-[240px] right-0 z-10 bg-paper border-t border-border px-6 py-4 flex items-center justify-end gap-3 max-md:p-4 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))] max-md:gap-3 max-md:z-40 max-md:border-[#111111] max-md:bg-[#FFFFFF]">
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
