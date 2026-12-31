"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Feather, FileText, Lightbulb, Link as LinkIcon, Loader2 } from "lucide-react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { cn } from "@/lib/utils";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { Button } from "@/components/ui/Button";
import { Disclosure } from "@/components/ui/Disclosure";
import { PageHeader } from "@/components/ui/PageHeader";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useClientStore } from "@/lib/stores/useClientStore";
import { campaignsApi, publishingApi, APIError } from "@/lib/api";
import { isPlanBlockedError } from "@/lib/plans/blocked";
import { useUIStore } from "@/lib/stores/useUIStore";
import { LengthSelector, type TargetLength } from "@/components/campaigns/LengthSelector";
import { TemplateSelector, type ArticleTemplate } from "@/components/campaigns/TemplateSelector";
import { GenerationModeSelector } from "@/components/campaigns/GenerationModeSelector";
import type { CampaignGenerationMode } from "@/lib/types";
import { VoiceBrainDump } from "@/components/campaigns/VoiceBrainDump";
import { useStickyFooter } from "@/hooks/useStickyFooter";

const VALID_ARTICLE_TEMPLATES: ArticleTemplate[] = ["standard", "how-to", "listicle", "thought-leadership"];

function platformLabel(platform: string): string {
  const MAP: Record<string, string> = {
    wordpress: "WordPress",
    "wordpress-com": "WordPress.com",
    webflow: "Webflow",
    x: "X",
    linkedin: "LinkedIn",
    github_pages: "GitHub Pages",
  };
  return MAP[platform] ?? platform;
}

const MAX_CHARS = 10000;
const MIN_CHARS = 20;
const MAX_TEXTAREA_HEIGHT = 480;

const DRAFT_KEY = (clientId: string) =>
  `personnapress:brain-dump-draft:${clientId}`;

const DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000;

type CampaignType = "blog_full" | "social_only";

/** The `?type` of the address ("blog_full" from Blog's "New article"); anything else is the default. */
function initialCampaignType(value: string | null): CampaignType {
  return value === "social_only" ? "social_only" : "blog_full";
}

const CAMPAIGN_TYPE_OPTIONS: ChoiceOption<CampaignType>[] = [
  {
    value: "blog_full",
    label: "Article and posts",
    hint: "An article, a post for each connected platform and a featured image.",
  },
  {
    value: "social_only",
    label: "Posts only",
    hint: "A post for each connected platform, no article. Featured image optional.",
  },
];

const VALID_GENERATION_MODES: CampaignGenerationMode[] = ["generate", "assist"];

interface BrainDumpDraft {
  brainDump: string;
  targetKeyword: string;
  supportingKeywords: string;
  targetAudience: string;
  targetLength: TargetLength;
  articleTemplate: ArticleTemplate;
  generationMode: CampaignGenerationMode;
  savedAt: string;
}

function formatDraftAge(savedAt: string): string {
  const diffMs = Date.now() - new Date(savedAt).getTime();
  if (isNaN(diffMs) || diffMs < 0) return "just now";
  const diffMin = Math.floor(diffMs / 60_000);
  const diffHr = Math.floor(diffMs / 3_600_000);
  const diffDay = Math.floor(diffMs / 86_400_000);

  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin} minute${diffMin === 1 ? "" : "s"} ago`;
  if (diffHr < 24) return `${diffHr} hour${diffHr === 1 ? "" : "s"} ago`;
  if (diffDay === 1) return "yesterday";
  return `${diffDay} days ago`;
}

function resizeTextarea(ta: HTMLTextAreaElement, maxH: number) {
  if (ta.scrollHeight >= maxH && parseFloat(ta.style.height || "0") >= maxH) {
    ta.style.overflowY = "auto";
    return;
  }
  const scrollY = window.scrollY;
  ta.style.height = "auto";
  const newH = Math.min(ta.scrollHeight, maxH);
  ta.style.height = `${newH}px`;
  ta.style.overflowY = ta.scrollHeight > maxH ? "auto" : "hidden";
  window.scrollTo({ top: scrollY, behavior: "instant" });
}

export default function NewCampaignPage() {
  const router = useRouter();
  // The segment's loading.tsx is the Suspense boundary useSearchParams needs.
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { clients, activeClientId, isInitialized } = useClientStore();
  const showUpgradePrompt = useUIStore((s) => s.showUpgradePrompt);
  const activeClient = clients.find((c) => c.id === activeClientId) ?? null;

  const typeParam = searchParams.get("type");
  const [campaignType, setCampaignType] = useState<CampaignType>(() => initialCampaignType(typeParam));
  // A new `?type` while the page stays mounted (Blog's "New article" from
  // here, or Create's notes card) sets the choice again. Adjusted during
  // render, not in an effect. The saved notes draft holds no content type, so
  // restoring it never overrides this.
  const [appliedTypeParam, setAppliedTypeParam] = useState(typeParam);
  if (typeParam !== appliedTypeParam) {
    setAppliedTypeParam(typeParam);
    setCampaignType(initialCampaignType(typeParam));
  }
  const [targetLength, setTargetLength] = useState<TargetLength>("600-1000");
  const [articleTemplate, setArticleTemplate] = useState<ArticleTemplate>("standard");
  const [generationMode, setGenerationMode] = useState<CampaignGenerationMode>("generate");
  const [generateImage, setGenerateImage] = useState(true);
  const [brainDump, setBrainDump] = useState("");
  const [targetKeyword, setTargetKeyword] = useState("");
  const [supportingKeywords, setSupportingKeywords] = useState("");
  const [targetAudience, setTargetAudience] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [limitExceeded, setLimitExceeded] = useState<{ message: string; nextTier: string } | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // Track which clientId we last auto-filled from, so we re-fill on client
  // switch and on async client-list load (when activeClientId is set before
  // clients arrive in the store).
  const lastAutoFilledClientId = useRef<string | null>(null);
  const [draftBanner, setDraftBanner] = useState<BrainDumpDraft | null>(null);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const userHasTypedRef = useRef(false);

  useEffect(() => {
    setGenerateImage(true);
  }, [campaignType]);

  useEffect(() => {
    const bvpAudience = activeClient?.brand_voice_profile?.target_audience ?? "";
    if (!bvpAudience) return;
    // Fill when: (a) field is empty, or (b) switching to a different client
    // whose BVP has an audience (overrides the previous client's auto-fill).
    const switchingClient = activeClientId !== lastAutoFilledClientId.current;
    if (targetAudience === "" || switchingClient) {
      setTargetAudience(bvpAudience);
      lastAutoFilledClientId.current = activeClientId ?? null;
    }
  }, [activeClientId, activeClient]);

  // Debounced autosave to localStorage (AC 1)
  useEffect(() => {
    if (!activeClientId || !userHasTypedRef.current) return;
    const anyContent = brainDump || targetKeyword || supportingKeywords || targetAudience;
    if (!anyContent) return;

    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      const draft: BrainDumpDraft = {
        brainDump,
        targetKeyword,
        supportingKeywords,
        targetAudience,
        targetLength,
        articleTemplate,
        generationMode,
        savedAt: new Date().toISOString(),
      };
      try {
        localStorage.setItem(DRAFT_KEY(activeClientId), JSON.stringify(draft));
      } catch {
        // localStorage quota exceeded -- silently ignore
      }
    }, 500);

    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, [brainDump, targetKeyword, supportingKeywords, targetAudience, targetLength, articleTemplate, generationMode, activeClientId]);

  // Load draft from localStorage on mount / client change (AC 2, AC 3)
  useEffect(() => {
    userHasTypedRef.current = false;
    if (!activeClientId) return;
    setDraftBanner(null);
    try {
      const raw = localStorage.getItem(DRAFT_KEY(activeClientId));
      if (!raw) return;
      const draft: BrainDumpDraft = JSON.parse(raw);
      if (!draft || typeof draft.savedAt !== "string" || !draft.savedAt) {
        localStorage.removeItem(DRAFT_KEY(activeClientId));
        return;
      }
      if (Date.now() - new Date(draft.savedAt).getTime() > DRAFT_TTL_MS) {
        localStorage.removeItem(DRAFT_KEY(activeClientId));
        return;
      }
      const validLengths: TargetLength[] = ["300-500", "600-1000", "1500-2500"];
      setDraftBanner({
        brainDump: typeof draft.brainDump === "string" ? draft.brainDump : "",
        targetKeyword: typeof draft.targetKeyword === "string" ? draft.targetKeyword : "",
        supportingKeywords: typeof draft.supportingKeywords === "string" ? draft.supportingKeywords : "",
        targetAudience: typeof draft.targetAudience === "string" ? draft.targetAudience : "",
        targetLength: validLengths.includes(draft.targetLength) ? draft.targetLength : "600-1000",
        articleTemplate: VALID_ARTICLE_TEMPLATES.includes(draft.articleTemplate) ? draft.articleTemplate : "standard",
        generationMode: VALID_GENERATION_MODES.includes(draft.generationMode) ? draft.generationMode : "generate",
        savedAt: draft.savedAt,
      });
    } catch {
      // Malformed JSON or localStorage unavailable -- silently ignore
    }
  }, [activeClientId]);

  // Auto-dismiss banner when user starts typing (AC 3, criterion 9)
  useEffect(() => {
    if (!draftBanner || !userHasTypedRef.current) return;
    const anyContent = brainDump || targetKeyword || supportingKeywords || targetAudience;
    if (anyContent) setDraftBanner(null);
  }, [brainDump, targetKeyword, supportingKeywords, targetAudience]);

  const { data: connectionsData } = useQuery({
    queryKey: ["platform-connections", activeClientId],
    queryFn: () => publishingApi.listConnections(activeClientId!),
    enabled: !!activeClientId,
    staleTime: 2 * 60_000,
  });

  // Notes become text posts. YouTube takes only a video, so nothing written here goes there.
  const connectedPlatforms = (connectionsData?.items ?? [])
    .filter((c) => c.connected && c.platform !== "youtube")
    .map((c) => platformLabel(c.platform));

  const charCount = brainDump.length;
  const linkCount = useMemo(
    () => (brainDump.match(/https?:\/\/[^\s]+/g) ?? []).length,
    [brainDump]
  );
  const hasProsePassage = useMemo(() => {
    if (!brainDump || brainDump.length < 30) return false;
    const sentences = brainDump.split(/[.!?]+/).map((s) => s.trim()).filter((s) => s.length > 10);
    const firstPersonSentences = sentences.filter((s) => /\bI\s+[a-z]/i.test(s));
    return firstPersonSentences.length >= 2;
  }, [brainDump]);
  const hasActiveClient = activeClient !== null;
  const hasBvp = activeClient?.brand_voice_profile_status === "ready";
  const isDisabled = charCount < MIN_CHARS || !hasActiveClient || isSubmitting;

  useEffect(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    resizeTextarea(ta, MAX_TEXTAREA_HEIGHT);
  }, [brainDump]);

  // iOS Safari ignores interactive-widget, so the layout viewport does not
  // shrink when the keyboard opens. Track how much of the layout viewport the
  // keyboard covers and lift the sticky submit area by that amount.
  const [keyboardOffset, setKeyboardOffset] = useState(0);
  // Below md the submit area sticks to the bottom: it sets --sticky-bottom
  // while stuck, so focus scrolls clear of it (WCAG 2.4.11).
  const submitBarRef = useStickyFooter();
  useEffect(() => {
    const vv = typeof window !== "undefined" ? window.visualViewport : null;
    if (!vv) return;
    const update = () => {
      setKeyboardOffset(Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop)));
    };
    vv.addEventListener("resize", update);
    vv.addEventListener("scroll", update);
    return () => {
      vv.removeEventListener("resize", update);
      vv.removeEventListener("scroll", update);
    };
  }, []);

  function handleChange(e: React.ChangeEvent<HTMLTextAreaElement>) {
    userHasTypedRef.current = true;
    setBrainDump(e.target.value.slice(0, MAX_CHARS));
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      return;
    }
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      if (!isDisabled) handleSubmit();
    }
  }

  function handleRestoreDraft() {
    if (!draftBanner) return;
    setBrainDump(draftBanner.brainDump);
    setTargetKeyword(draftBanner.targetKeyword);
    setSupportingKeywords(draftBanner.supportingKeywords);
    setTargetAudience(draftBanner.targetAudience);
    setTargetLength(
      ["300-500", "600-1000", "1500-2500"].includes(draftBanner.targetLength)
        ? (draftBanner.targetLength as TargetLength)
        : "600-1000"
    );
    setArticleTemplate(
      VALID_ARTICLE_TEMPLATES.includes(draftBanner.articleTemplate)
        ? draftBanner.articleTemplate
        : "standard"
    );
    setGenerationMode(
      VALID_GENERATION_MODES.includes(draftBanner.generationMode)
        ? draftBanner.generationMode
        : "generate"
    );
    setDraftBanner(null);
  }

  function handleDiscardDraft() {
    setDraftBanner(null);
    if (!activeClientId) return;
    localStorage.removeItem(DRAFT_KEY(activeClientId));
  }

  async function handleSubmit() {
    if (!activeClient) return;
    setIsSubmitting(true);
    setError(null);
    setLimitExceeded(null);
    try {
      const data = await campaignsApi.create({
        client_id: activeClient.id,
        brain_dump: brainDump.trim(),
        target_keyword: campaignType === "blog_full" ? (targetKeyword.trim() || null) : null,
        secondary_keywords: campaignType === "blog_full" ? (supportingKeywords.trim() || null) : null,
        target_audience: targetAudience.trim() || null,
        campaign_type: campaignType,
        skip_image: !generateImage,
        target_word_count: campaignType === "blog_full" ? targetLength : null,
        article_template: campaignType === "blog_full" ? articleTemplate : null,
        generation_mode: generationMode,
      });
      setBrainDump("");
      setTargetKeyword("");
      setSupportingKeywords("");
      setTargetAudience("");
      setIsSubmitting(false);
      if (activeClientId) localStorage.removeItem(DRAFT_KEY(activeClientId));
      router.push(`/campaigns/${data.campaign_id}?job_id=${data.job_id}`);
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    } catch (err: unknown) {
      if (isPlanBlockedError(err)) {
        showUpgradePrompt(err.message);
        // Refetch the plan so the upgrade banner shows.
        void queryClient.invalidateQueries({ queryKey: ["subscription"] });
      } else if (err instanceof APIError && err.code === "CAMPAIGN_LIMIT_EXCEEDED") {
        setLimitExceeded({ message: err.message, nextTier: "" });
      } else {
        const msg =
          err instanceof Error
            ? err.message
            : "Something went wrong. Please try again.";
        setError(msg);
      }
      setIsSubmitting(false);
    }
  }

  return (
    <div
      data-testid="brain-dump-page"
      className="max-w-2xl mx-auto max-md:min-h-[calc(100dvh-7.5rem)] max-md:flex max-md:flex-col"
    >
      <PageHeader
        title="Write from my notes"
        back={{ href: "/campaigns", label: "Back to Content" }}
      />

      {draftBanner && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center gap-3 border border-ink/10 bg-[#F9F9F6] rounded-none px-4 py-3 mb-6 animate-[slideDown_150ms_ease-out]"
        >
          <FileText size={12} aria-hidden="true" className="shrink-0 text-graphite" />
          <p className="text-xs font-mono text-graphite flex-1">
            Unsaved draft from {formatDraftAge(draftBanner.savedAt)}.
          </p>
          <button
            type="button"
            onClick={handleRestoreDraft}
            className="text-xs font-mono text-ink underline underline-offset-2 min-h-[44px] px-2 hover:text-graphite transition-colors duration-100"
          >
            Restore
          </button>
          <button
            type="button"
            onClick={handleDiscardDraft}
            className="text-xs font-mono text-graphite underline underline-offset-2 min-h-[44px] px-2 hover:text-ink transition-colors duration-100"
          >
            Discard
          </button>
        </div>
      )}

      {hasActiveClient ? (
        <p className="text-xs font-mono text-graphite mb-4">
          Writing for:{" "}
          <span className="text-ink font-medium">{activeClient.name}</span>
        </p>
      ) : null}

      {hasActiveClient && connectedPlatforms.length > 0 && (
        <p className="font-mono text-xs text-graphite mb-6">
          Publishing to:{" "}
          <span className="text-ink">{connectedPlatforms.join(" · ")}</span>
        </p>
      )}

      {hasActiveClient && connectionsData !== undefined && connectedPlatforms.length === 0 && (
        <div className="mb-6 border border-ink/10 bg-paper px-4 py-3">
          <p className="text-sm font-mono text-graphite">
            No platforms connected.{" "}
            <Link
              href={`/clients/${activeClient!.id}/connections`}
              className="underline hover:text-ink"
            >
              Connect a platform
            </Link>
            {" "}to publish after approval.
          </p>
        </div>
      )}

      {isInitialized && !hasActiveClient && (
        <div className="mb-6 border border-danger/20 bg-danger/5 px-4 py-3">
          <p className="text-sm font-mono text-danger">
            Select a client first using the client switcher in the navigation.
          </p>
          <Link
            href="/clients"
            className="text-xs font-mono text-danger underline mt-1 inline-block"
          >
            Go to Clients
          </Link>
        </div>
      )}

      {hasActiveClient && !hasBvp && (
        <div className="mb-6 border border-ink/10 bg-paper px-4 py-3">
          <p className="text-sm font-mono text-graphite">
            This client has no voice profile yet. Content will be generated
            without brand alignment.{" "}
            <Link
              href={`/clients/${activeClient!.id}/voice`}
              className="underline hover:text-ink"
            >
              Set up a voice profile first.
            </Link>
          </p>
        </div>
      )}

      {limitExceeded && (
        <InlineAlert
          tone="act"
          className="mb-6"
          action={{ href: CHOOSE_PLAN_HREF, children: "See plans" }}
        >
          {limitExceeded.message}
        </InlineAlert>
      )}

      {error && (
        // role="alert": the failure is announced when it appears (WCAG 4.1.3).
        <div role="alert" className="mb-6 border border-danger/20 bg-danger/5 px-4 py-3">
          <p className="text-sm font-mono text-danger">{error}</p>
        </div>
      )}

      <div className="mb-6">
        <ChoiceGroup
          label="Content type"
          layout="cards"
          options={CAMPAIGN_TYPE_OPTIONS}
          value={campaignType}
          onChange={setCampaignType}
        />
        {campaignType === "social_only" && (
          <p
            role="status"
            aria-live="polite"
            className="mt-2 font-mono text-xs text-graphite border-l-2 border-ink/30 pl-3"
          >
            Shorter generation time. Publish to all connected social platforms after approval.
          </p>
        )}
      </div>

      <div className="space-y-2 mb-4">
        <label htmlFor="notes-input" className="block font-body text-label text-graphite">
          Your notes
        </label>
        <VoiceBrainDump
          onTranscript={(t) => {
            const clamped = t.slice(0, MAX_CHARS);
            setBrainDump(clamped);
            setTimeout(() => {
              if (textareaRef.current) {
                resizeTextarea(textareaRef.current, MAX_TEXTAREA_HEIGHT);
                textareaRef.current.setSelectionRange(clamped.length, clamped.length);
              }
            }, 0);
          }}
        />
        <textarea
          id="notes-input"
          ref={textareaRef}
          value={brainDump}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          placeholder={generationMode === "assist"
            ? "Paste the post you already wrote. It will be kept as written, only cleaned up and fit to each platform."
            : `e.g. "I ran a 90-day test comparing 3 LinkedIn posting strategies, daily tips vs. 3x storytelling vs. 2x case studies. Case studies drove 4x more DMs. Most people post daily tips because it feels safe. Here's what I found and why I switched..."`
          }
          className={cn(
            "w-full bg-transparent resize-none font-mono text-sm max-md:text-base text-ink leading-[1.7]",
            "border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink",
            "py-3 focus:outline-none transition-[border-width] duration-100 min-h-[200px]",
            "placeholder:text-graphite"
          )}
          rows={8}
        />
        <p
          className={cn(
            "text-xs font-mono",
            charCount > 0 && charCount < MIN_CHARS ? "text-danger" : "text-graphite"
          )}
        >
          {charCount} / {MAX_CHARS.toLocaleString()} characters
        </p>
        <div aria-live="polite" aria-atomic="true">
          {charCount > 0 && charCount < 150 && (
            <p className="flex items-center gap-1 text-xs font-mono text-[#555555] mt-1">
              <Lightbulb size={12} aria-hidden="true" />
              Tip: include a specific number, personal outcome, or named tool for best results.
            </p>
          )}
          {charCount >= 150 && !hasProsePassage && (
            <p className="flex items-center gap-1 text-xs font-mono text-[#555555] mt-1">
              <Feather size={12} aria-hidden="true" />
              Tip: write 2-3 sentences in your own voice, they will be kept as written.
            </p>
          )}
        </div>
        <div aria-live="polite" aria-atomic="true">
          {linkCount > 0 && (
            <p className="flex items-center gap-1 text-xs font-mono text-sky-600 mt-1">
              <LinkIcon size={12} aria-hidden="true" />
              {linkCount === 1 ? "1 link detected" : `${linkCount} links detected`}, will be cited in your article
            </p>
          )}
        </div>
        <Disclosure className="mt-2" label="Tips for better results">
          <ul role="list" className="mt-2 border border-border bg-paper p-3 rounded-none list-none space-y-2 text-sm text-graphite">
            <li className="text-ink">
              Write the sentences you care most about in full, they will appear in your article nearly word for word
            </li>
            <li>Start with a specific number, date, or outcome:{" "}
              <code className="font-mono text-xs bg-paper-deep px-1">
                I increased conversion 28% in 6 weeks
              </code>
            </li>
            <li>Mention tools or platforms by name:{" "}
              <code className="font-mono text-xs bg-paper-deep px-1">
                We switched from Mailchimp to ConvertKit
              </code>
            </li>
            <li>Use first-person:{" "}
              <code className="font-mono text-xs bg-paper-deep px-1">I found</code>,{" "}
              <code className="font-mono text-xs bg-paper-deep px-1">I tested</code>,{" "}
              <code className="font-mono text-xs bg-paper-deep px-1">my client saw</code>
            </li>
            <li>Describe the before/after or the problem you solved</li>
          </ul>
        </Disclosure>
      </div>

      <GenerationModeSelector value={generationMode} onChange={setGenerationMode} contentType={campaignType} />

      <div className={`grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none ${
        campaignType === "blog_full" ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
      }`}>
        <div className="overflow-hidden" inert={campaignType === "social_only"}>
          {generationMode === "generate" && (
            <>
              <LengthSelector value={targetLength} onChange={setTargetLength} />
              <TemplateSelector value={articleTemplate} onChange={setArticleTemplate} />
            </>
          )}

          <div className="space-y-1 mb-2">
            <label htmlFor="focus-keyword" className="font-mono text-xs text-graphite uppercase tracking-widest">
              Focus keyword <span className="normal-case">(optional)</span>
            </label>
            <input
              type="text"
              id="focus-keyword"
              value={targetKeyword}
              onChange={(e) => { userHasTypedRef.current = true; setTargetKeyword(e.target.value); }}
              maxLength={200}
              placeholder="e.g. how to scale a subscription mobile app"
              className="w-full bg-transparent font-mono text-sm text-ink border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink py-2 focus:outline-none transition-all placeholder:text-graphite max-md:text-base"
            />
          </div>

          <div className="space-y-1 mb-2">
            <label htmlFor="supporting-keywords" className="font-mono text-xs text-graphite uppercase tracking-widest">
              Supporting keywords <span className="normal-case">(optional)</span>
            </label>
            <input
              type="text"
              id="supporting-keywords"
              aria-describedby="supporting-keywords-hint"
              value={supportingKeywords}
              onChange={(e) => { userHasTypedRef.current = true; setSupportingKeywords(e.target.value); }}
              maxLength={500}
              placeholder="e.g. SaaS growth, bootstrapped startup, MRR expansion"
              className="w-full bg-transparent font-mono text-sm text-ink border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink py-2 focus:outline-none transition-all placeholder:text-graphite max-md:text-base"
            />
            <p id="supporting-keywords-hint" className="font-mono text-xs text-graphite normal-case tracking-normal">
              Comma-separated. Each mentioned once naturally within the first 500 words.
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-1 mb-6">
        <label htmlFor="target-audience" className="font-mono text-xs text-graphite uppercase tracking-widest">
          Target audience <span className="normal-case">(optional)</span>
        </label>
        <input
          type="text"
          id="target-audience"
          value={targetAudience}
          onChange={(e) => { userHasTypedRef.current = true; setTargetAudience(e.target.value); }}
          maxLength={500}
          placeholder="e.g. indie app developers, solo founders building iOS apps"
          className="w-full bg-transparent font-mono text-sm text-ink border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink py-2 focus:outline-none transition-all placeholder:text-graphite max-md:text-base"
        />
      </div>

      <div className="mb-6">
        <label className="flex items-start gap-3 cursor-pointer">
          <input
            type="checkbox"
            checked={generateImage}
            onChange={(e) => setGenerateImage(e.target.checked)}
            className="mt-0.5 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1"
            aria-describedby={generateImage ? undefined : "image-skip-hint"}
          />
          <span className="flex flex-col gap-0.5">
            <span className="font-mono text-xs text-graphite uppercase tracking-widest">
              AI featured image
            </span>
            {!generateImage && (
              <span
                id="image-skip-hint"
                role="status"
                aria-live="polite"
                className="font-mono text-xs text-graphite"
              >
                Upload your own image from the approval page.
              </span>
            )}
          </span>
        </label>
      </div>

      <div
        ref={submitBarRef}
        data-testid="brain-dump-submit-area"
        style={{ "--kb-offset": `${keyboardOffset}px` } as React.CSSProperties}
        className="max-md:sticky max-md:bottom-[var(--kb-offset,0px)] max-md:z-10 max-md:mt-auto max-md:-mx-4 max-md:px-4 max-md:py-3 max-md:pb-[calc(0.75rem+env(safe-area-inset-bottom))] max-md:bg-paper max-md:border-t max-md:border-[#E5E5E5]"
      >
        <Button
          variant="primary"
          disabled={isDisabled}
          onClick={handleSubmit}
          className="w-full md:w-auto"
        >
          {isSubmitting ? (
            <>
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              Starting generation...
            </>
          ) : (
            "Generate campaign"
          )}
        </Button>
        {hasActiveClient && !isSubmitting && (
          <p className="max-md:hidden text-xs font-mono text-graphite mt-2">
            Tip: Cmd+Enter submits
          </p>
        )}
      </div>
    </div>
  );
}
