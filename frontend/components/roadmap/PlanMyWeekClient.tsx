"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ChevronDown, ChevronUp, Minus, Plus } from "lucide-react";
import Link from "next/link";
import { useClientStore } from "@/lib/stores/useClientStore";
import { APIError, clientsApi, subscriptionsApi, roadmapsApi } from "@/lib/api";
import { usePlatformConnections } from "@/hooks/usePlatformConnections";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/utils";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { browserTimeZone } from "@/lib/utcDate";
import { VoiceBrainDump } from "@/components/campaigns/VoiceBrainDump";
import type { ClientResponse, RoadmapConfig } from "@/lib/types";

const MAX_CHARS = 10_000;
const MIN_CHARS = 20;

interface PlanConfig {
  linkedinOn: boolean;
  linkedinCount: number;
  twitterOn: boolean;
  twitterCount: number;
  facebookOn: boolean;
  facebookCount: number;
  instagramOn: boolean;
  instagramCount: number;
  blogOn: boolean;
  generateImages: boolean;
}

type SaveState = "idle" | "saving" | "saved" | "error" | "generating";

const SAVE_ERROR_COPY: Partial<Record<SaveState, string>> = {
  error: "We could not save your settings. Try again.",
  generating: "Settings apply to your next plan. Wait until this one is ready.",
};

const DEFAULT_CONFIG: PlanConfig = {
  linkedinOn: false,
  linkedinCount: 3,
  twitterOn: false,
  twitterCount: 5,
  facebookOn: false,
  facebookCount: 3,
  instagramOn: false,
  instagramCount: 3,
  blogOn: true,
  generateImages: true,
};

function Toggle({
  id,
  label,
  checked,
  onChange,
  disabled = false,
}: {
  id: string;
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label
      htmlFor={id}
      className={cn(
        "flex items-center gap-1 min-h-[44px] select-none",
        disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer"
      )}
    >
      {/* A 44px hit area around the 20px track. */}
      <button
        type="button"
        id={id}
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => { if (!disabled) onChange(!checked); }}
        className={cn(
          "group inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center focus-visible:outline-none",
          "disabled:cursor-not-allowed"
        )}
      >
        <span
          className={cn(
            "relative inline-flex h-5 w-9 items-center border border-[#111111] transition-colors motion-reduce:transition-none",
            "group-focus-visible:ring-2 group-focus-visible:ring-[#111111] group-focus-visible:ring-offset-1",
            checked ? "bg-[#111111]" : "bg-white"
          )}
          aria-hidden="true"
        >
          <span
            className={cn(
              "inline-block h-3 w-3 transform transition-transform motion-reduce:transition-none border border-[#111111]",
              checked ? "translate-x-[18px] bg-white" : "translate-x-1 bg-[#111111]"
            )}
          />
        </span>
      </button>
      <span className="font-body text-sm text-ink">{label}</span>
    </label>
  );
}

const STEPPER_BUTTON_CLASSES =
  "size-11 flex items-center justify-center border border-[#111111] text-ink disabled:opacity-40 hover:bg-[#FFF1B8] transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1";

function Spinner({
  platform,
  value,
  onChange,
  min,
  max,
}: {
  /** Names the buttons and the value: "Fewer LinkedIn posts". */
  platform: string;
  value: number;
  onChange: (v: number) => void;
  min: number;
  max: number;
}) {
  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        aria-label={`Fewer ${platform} posts`}
        disabled={value <= min}
        onClick={() => onChange(Math.max(min, value - 1))}
        className={STEPPER_BUTTON_CLASSES}
      >
        <Minus className="size-4" aria-hidden="true" />
      </button>
      <span className="font-mono text-sm text-ink min-w-[2ch] text-center" aria-live="polite">
        {value}
        <span className="sr-only"> {platform} post{value === 1 ? "" : "s"}</span>
      </span>
      <button
        type="button"
        aria-label={`More ${platform} posts`}
        disabled={value >= max}
        onClick={() => onChange(Math.min(max, value + 1))}
        className={STEPPER_BUTTON_CLASSES}
      >
        <Plus className="size-4" aria-hidden="true" />
      </button>
    </div>
  );
}

/** `{ timezone }` when the browser reports a zone, else nothing (no key). */
function zoneField(): { timezone?: string } {
  const zone = browserTimeZone();
  return zone ? { timezone: zone } : {};
}

/**
 * Send a create or Save body. When it carried a zone the server does not know
 * (a 422: an old server zone list, an odd browser name), send it once more
 * without the zone so the request is never stuck.
 */
async function sendWithZoneFallback<B extends { timezone?: string }, T>(
  body: B,
  send: (body: B) => Promise<T>
): Promise<T> {
  try {
    return await send(body);
  } catch (err: unknown) {
    if (!(err instanceof APIError && err.status === 422 && "timezone" in body)) throw err;
    const withoutZone = { ...body };
    delete withoutZone.timezone;
    return send(withoutZone);
  }
}

export function PlanMyWeekClient() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { activeClientId } = useClientStore();

  const [panelOpen, setPanelOpen] = useState(true);
  const panelId = useId();
  const [saveState, setSaveState] = useState<SaveState>("idle");
  // The client a save belongs to: a result that lands after a switch is dropped.
  const activeClientRef = useRef(activeClientId);
  const [storedConfig, setConfig] = useState<PlanConfig>(DEFAULT_CONFIG);
  const configPopulated = useRef(false);

  const [brainDump, setBrainDump] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: subscription } = useQuery({
    queryKey: ["subscription-me"],
    queryFn: () => subscriptionsApi.getMe(),
    staleTime: 60_000,
  });

  const { data: clientData } = useQuery({
    queryKey: ["client", activeClientId],
    queryFn: () => clientsApi.get(activeClientId!),
    enabled: !!activeClientId,
    staleTime: 5 * 60_000,
  });

  const { data: connectionsData } = usePlatformConnections(activeClientId);
  const connectedPlatforms = new Set(
    (connectionsData?.items ?? [])
      .filter((c) => c.connected)
      .map((c) => c.platform)
  );
  const hasLinkedIn = connectionsData ? connectedPlatforms.has("linkedin") : true;
  const hasTwitter = connectionsData ? connectedPlatforms.has("x") : true;
  const hasFacebook = connectionsData ? connectedPlatforms.has("facebook_page") : true;
  const hasInstagram = connectionsData ? connectedPlatforms.has("instagram") : true;

  // A platform that is not connected is off, whatever the stored setting says.
  const config: PlanConfig = {
    ...storedConfig,
    linkedinOn: storedConfig.linkedinOn && hasLinkedIn,
    twitterOn: storedConfig.twitterOn && hasTwitter,
    facebookOn: storedConfig.facebookOn && hasFacebook,
    instagramOn: storedConfig.instagramOn && hasInstagram,
  };

  useEffect(() => {
    configPopulated.current = false;
    activeClientRef.current = activeClientId;
  }, [activeClientId]);

  useEffect(() => {
    if (configPopulated.current || !clientData?.roadmap_config) return;
    const cfg = clientData.roadmap_config;
    configPopulated.current = true;
    setConfig({
      linkedinOn: (cfg.linkedin_count ?? 0) > 0,
      linkedinCount: (cfg.linkedin_count ?? 0) > 0 ? cfg.linkedin_count : 3,
      twitterOn: (cfg.twitter_count ?? 0) > 0,
      twitterCount: (cfg.twitter_count ?? 0) > 0 ? cfg.twitter_count : 5,
      facebookOn: (cfg.facebook_count ?? 0) > 0,
      facebookCount: (cfg.facebook_count ?? 0) > 0 ? cfg.facebook_count : 3,
      instagramOn: (cfg.instagram_count ?? 0) > 0,
      instagramCount: (cfg.instagram_count ?? 0) > 0 ? cfg.instagram_count : 3,
      blogOn: cfg.blog_enabled ?? true,
      generateImages: cfg.images_enabled ?? true,
    });
  }, [clientData]);

  useEffect(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${ta.scrollHeight}px`;
  }, [brainDump]);

  const handleTranscript = (text: string) => {
    setBrainDump((prev) => {
      const trimmed = text.trim();
      if (!trimmed) return prev;
      const combined =
        prev.trim() === "" ? trimmed : `${prev.trimEnd()}\n\n${trimmed}`;
      return combined.slice(0, MAX_CHARS);
    });
    setTimeout(() => {
      const ta = textareaRef.current;
      if (ta) {
        ta.style.height = "auto";
        ta.style.height = `${ta.scrollHeight}px`;
        ta.setSelectionRange(ta.value.length, ta.value.length);
      }
    }, 0);
  };

  const imageQuota = subscription
    ? subscription.plan_limits.image_gens - subscription.image_gen_used
    : null;

  const instagramPosts = config.instagramOn ? config.instagramCount : 0;

  const totalPosts =
    (config.linkedinOn ? config.linkedinCount : 0) +
    (config.twitterOn ? config.twitterCount : 0) +
    (config.facebookOn ? config.facebookCount : 0) +
    instagramPosts +
    (config.blogOn ? 1 : 0);

  const imageQuotaLocked = imageQuota !== null && imageQuota <= 0;

  // Instagram cannot publish without an image. Warn when Instagram is enabled but
  // image generation is off or the remaining quota cannot cover every Instagram post.
  const imagesEffectivelyOn = config.generateImages && !imageQuotaLocked;
  const instagramImageShortfall =
    instagramPosts > 0 &&
    (!imagesEffectivelyOn ||
      (imageQuota !== null && imageQuota < instagramPosts));
  const roadmapsUsed = subscription?.roadmaps_used ?? 0;
  const roadmapsLimit = subscription?.plan_limits.roadmaps ?? Infinity;
  const roadmapLimitHit = roadmapsUsed >= roadmapsLimit;

  const charCount = brainDump.length;
  const isDisabled =
    charCount < MIN_CHARS ||
    !activeClientId ||
    isSubmitting ||
    roadmapLimitHit ||
    totalPosts === 0;

  function updateConfig(patch: Partial<PlanConfig>) {
    setConfig((prev) => ({ ...prev, ...patch }));
    setSaveState("idle");
  }

  // The one mapping from panel state to the stored config (create and Save).
  function toRoadmapConfig(): RoadmapConfig {
    return {
      linkedin_count: config.linkedinOn ? config.linkedinCount : 0,
      twitter_count: config.twitterOn ? config.twitterCount : 0,
      facebook_count: config.facebookOn ? config.facebookCount : 0,
      instagram_count: config.instagramOn ? config.instagramCount : 0,
      blog_enabled: config.blogOn,
      // The stored preference: the quota lock only applies when a plan is created.
      images_enabled: config.generateImages,
      // The plan's slot hours run in the browser's zone (the server keeps the
      // stored one when the key is absent).
      ...zoneField(),
    };
  }

  async function handleSubmit() {
    if (!activeClientId || isDisabled) return;
    setIsSubmitting(true);
    setError(null);
    try {
      const { images_enabled, ...counts } = toRoadmapConfig();
      const { roadmap_id } = await sendWithZoneFallback(
        {
          brain_dump: brainDump,
          client_id: activeClientId,
          ...counts,
          generate_images: images_enabled && !imageQuotaLocked,
        },
        roadmapsApi.create
      );
      // The plan reads its lanes from this config: keep the cached copy fresh.
      void queryClient.invalidateQueries({ queryKey: ["client", activeClientId] });
      router.push(`/roadmap/${roadmap_id}/review`);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Something went wrong. Try again."
      );
      setIsSubmitting(false);
    }
  }

  async function handlePanelSave() {
    if (!activeClientId || saveState === "saving") return;
    const clientId = activeClientId;
    setSaveState("saving");
    try {
      const { roadmap_config } = await sendWithZoneFallback(toRoadmapConfig(), (body) =>
        roadmapsApi.patchConfig(clientId, body)
      );
      queryClient.setQueryData<ClientResponse>(["client", clientId], (prev) =>
        prev ? { ...prev, roadmap_config } : prev
      );
      void queryClient.invalidateQueries({ queryKey: ["client", clientId] });
      if (activeClientRef.current !== clientId) return;
      setSaveState("saved");
      setPanelOpen(false);
    } catch (err: unknown) {
      if (activeClientRef.current !== clientId) return;
      setSaveState(
        err instanceof APIError && err.code === "PLAN_GENERATING" ? "generating" : "error"
      );
    }
  }

  function togglePanel(open: boolean) {
    setPanelOpen(open);
    // Reopening the panel clears the saved state.
    if (open) setSaveState((prev) => (prev === "saved" ? "idle" : prev));
  }

  return (
    <div className="max-w-2xl mx-auto">
      <Link
        href="/roadmap"
        className="inline-flex items-center gap-2 min-h-[44px] text-sm text-graphite hover:text-ink transition-colors font-mono mb-6"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        Back to plans
      </Link>
      <header className="mb-8">
        <h1 className="font-display text-3xl font-bold text-ink">
          Plan My Week
        </h1>
      </header>

      {roadmapLimitHit && (
        <div className="mb-6 border border-danger px-4 py-3" role="alert">
          <p className="font-body text-sm text-danger">
            You have used all your Plan My Week plans for this billing cycle.{" "}
            <Link href={CHOOSE_PLAN_HREF} className="underline">
              Upgrade your plan
            </Link>
          </p>
        </div>
      )}

      {/* Settings panel */}
      <div className="mb-6 bg-white border border-[#E5E5E5]">
        <div className="flex items-center justify-between px-4 py-1 border-b border-[#E5E5E5]">
          <p className="font-body text-xs text-graphite uppercase tracking-[0.08em]">
            This week&apos;s plan
          </p>
          <div className="flex items-center gap-3">
            {saveState === "saved" && !panelOpen && (
              <span className="font-body text-xs text-graphite" role="status">
                Saved
              </span>
            )}
            {saveState === "saved" && !panelOpen && (
              <button
                type="button"
                onClick={() => togglePanel(true)}
                className="inline-flex items-center min-h-[44px] font-body text-xs text-graphite underline hover:text-ink transition-colors"
              >
                Change plan
              </button>
            )}
            <button
              type="button"
              aria-label="Plan settings"
              aria-expanded={panelOpen}
              aria-controls={panelId}
              onClick={() => togglePanel(!panelOpen)}
              className="inline-flex items-center justify-center min-h-[44px] min-w-[44px] -mr-3 text-graphite hover:text-ink transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
            >
              {panelOpen ? (
                <ChevronUp className="w-4 h-4" aria-hidden="true" />
              ) : (
                <ChevronDown className="w-4 h-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        <div id={panelId} hidden={!panelOpen}>
          <div className="px-4 py-4 space-y-4">
            {/* LinkedIn */}
            <div className="space-y-1">
              <div className="flex items-center gap-4">
                <Toggle
                  id="linkedin-toggle"
                  label="LinkedIn"
                  checked={config.linkedinOn}
                  onChange={(v) => updateConfig({ linkedinOn: v })}
                  disabled={!hasLinkedIn}
                />
                {config.linkedinOn && (
                  <Spinner
                    platform="LinkedIn"
                    value={config.linkedinCount}
                    onChange={(v) => updateConfig({ linkedinCount: v })}
                    min={1}
                    max={7}
                  />
                )}
              </div>
              {!hasLinkedIn && activeClientId && connectionsData && (
                <p className="font-body text-xs text-graphite">
                  Not connected.{" "}
                  <Link href={`/clients/${activeClientId}/connections`} className="underline hover:text-ink">
                    Connect LinkedIn
                  </Link>
                </p>
              )}
            </div>

            {/* X/Twitter */}
            <div className="space-y-1">
              <div className="flex items-center gap-4">
                <Toggle
                  id="twitter-toggle"
                  label="X / Twitter"
                  checked={config.twitterOn}
                  onChange={(v) => updateConfig({ twitterOn: v })}
                  disabled={!hasTwitter}
                />
                {config.twitterOn && (
                  <Spinner
                    platform="X"
                    value={config.twitterCount}
                    onChange={(v) => updateConfig({ twitterCount: v })}
                    min={1}
                    max={14}
                  />
                )}
              </div>
              {!hasTwitter && activeClientId && connectionsData && (
                <p className="font-body text-xs text-graphite">
                  Not connected.{" "}
                  <Link href={`/clients/${activeClientId}/connections`} className="underline hover:text-ink">
                    Connect X
                  </Link>
                </p>
              )}
            </div>

            {/* Facebook */}
            <div className="space-y-1">
              <div className="flex items-center gap-4">
                <Toggle
                  id="facebook-toggle"
                  label="Facebook"
                  checked={config.facebookOn}
                  onChange={(v) => updateConfig({ facebookOn: v })}
                  disabled={!hasFacebook}
                />
                {config.facebookOn && (
                  <Spinner
                    platform="Facebook"
                    value={config.facebookCount}
                    onChange={(v) => updateConfig({ facebookCount: v })}
                    min={1}
                    max={7}
                  />
                )}
              </div>
              {!hasFacebook && activeClientId && connectionsData && (
                <p className="font-body text-xs text-graphite">
                  Not connected.{" "}
                  <Link href={`/clients/${activeClientId}/connections`} className="underline hover:text-ink">
                    Connect Facebook
                  </Link>
                </p>
              )}
            </div>

            {/* Instagram */}
            <div className="space-y-1">
              <div className="flex items-center gap-4">
                <Toggle
                  id="instagram-toggle"
                  label="Instagram"
                  checked={config.instagramOn}
                  onChange={(v) => updateConfig({ instagramOn: v })}
                  disabled={!hasInstagram}
                />
                {config.instagramOn && (
                  <Spinner
                    platform="Instagram"
                    value={config.instagramCount}
                    onChange={(v) => updateConfig({ instagramCount: v })}
                    min={1}
                    max={7}
                  />
                )}
              </div>
              {!hasInstagram && activeClientId && connectionsData && (
                <p className="font-body text-xs text-graphite">
                  Not connected.{" "}
                  <Link href={`/clients/${activeClientId}/connections`} className="underline hover:text-ink">
                    Connect Instagram
                  </Link>
                </p>
              )}
            </div>

            {/* Blog */}
            <Toggle
              id="blog-toggle"
              label="Blog post"
              checked={config.blogOn}
              onChange={(v) => updateConfig({ blogOn: v })}
            />

            {/* Image generation */}
            <div className="pt-1 border-t border-[#E5E5E5]">
              <div className="flex items-center gap-4 mt-3">
                <Toggle
                  id="images-toggle"
                  label="Generate images"
                  checked={imageQuotaLocked ? false : config.generateImages}
                  onChange={(v) => updateConfig({ generateImages: v })}
                  disabled={imageQuotaLocked}
                />
                {imageQuotaLocked && (
                  <span className="font-body text-xs text-graphite">(quota reached)</span>
                )}
              </div>
              {!imageQuotaLocked && config.generateImages && imageQuota !== null && (
                <>
                  {imageQuota < totalPosts ? (
                    <div className="mt-2 bg-[#FFF1B8] border border-[#111111] px-3 py-2">
                      <p className="font-body text-xs text-ink">
                        You have {imageQuota} generated image{imageQuota === 1 ? "" : "s"} left this cycle, so{" "}
                        {imageQuota} of your {totalPosts} posts will get one.
                      </p>
                    </div>
                  ) : (
                    <p className="font-body text-xs text-graphite mt-2">
                      You have {imageQuota} image generation{imageQuota === 1 ? "" : "s"} left this cycle.
                    </p>
                  )}
                </>
              )}
              {imageQuotaLocked && (
                <p className="font-body text-xs text-graphite mt-2">
                  No image generations remaining this cycle.{" "}
                  <Link href={CHOOSE_PLAN_HREF} className="underline hover:text-ink">
                    Upgrade
                  </Link>
                </p>
              )}
            </div>

            {/* Instagram publish-safety warning */}
            {instagramImageShortfall && (
              <div className="bg-[#FFF1B8] border border-[#111111] px-3 py-2" role="status">
                <p className="font-body text-xs text-ink">
                  Instagram posts need an image to publish. Turn on Generate images or they will be skipped.
                </p>
              </div>
            )}

            <div className="pt-2 space-y-2">
              <Button
                type="button"
                variant="secondary"
                onClick={handlePanelSave}
                disabled={!activeClientId || saveState === "saving"}
                className="text-xs"
              >
                {saveState === "saving" ? "Saving..." : "Save settings"}
              </Button>
              {SAVE_ERROR_COPY[saveState] && (
                <p className="font-body text-xs text-danger" role="alert">
                  {SAVE_ERROR_COPY[saveState]}
                </p>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Brain dump */}
      <div className="mb-6">
        <label
          htmlFor="brain-dump"
          className="block font-body text-xs text-graphite uppercase tracking-[0.08em] mb-2"
        >
          What&apos;s on your mind this week?
        </label>
        <VoiceBrainDump onTranscript={handleTranscript} />
        <textarea
          id="brain-dump"
          ref={textareaRef}
          value={brainDump}
          onChange={(e) => setBrainDump(e.target.value.slice(0, MAX_CHARS))}
          placeholder="Record or type everything on your mind this week: the wins, the lessons, the opinions, the numbers. The more raw material you give, the more distinct angles we can turn it into. No structure needed."
          className={cn(
            "w-full bg-transparent resize-none font-mono text-sm text-ink leading-[1.7]",
            "border-0 border-b border-ink/20 focus:border-b-2 focus:border-ink",
            "py-3 focus:outline-none transition-all",
            "placeholder:text-graphite/40"
          )}
          style={{ minHeight: "160px" }}
          rows={6}
          aria-label="What's on your mind this week?"
        />
        <p className="font-body text-xs text-graphite mt-1">
          {charCount.toLocaleString()} / {MAX_CHARS.toLocaleString()} characters
        </p>
      </div>

      {error && (
        <div className="mb-4 border border-danger/20 bg-danger/5 px-4 py-3" role="alert">
          <p className="font-body text-sm text-danger">{error}</p>
        </div>
      )}

      <Button
        type="button"
        variant="primary"
        disabled={isDisabled}
        aria-disabled={isDisabled}
        onClick={handleSubmit}
        className="w-full sm:w-auto"
      >
        {isSubmitting ? "Planning your week..." : "Plan My Week"}
      </Button>
    </div>
  );
}
