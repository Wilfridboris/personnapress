"use client";

import { forwardRef, useState, useEffect, useId, useMemo, useRef, useCallback, type ReactNode } from "react";
import { ChevronDown, ChevronUp, Lightbulb, Link as LinkIcon, Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { APIError, accountApi, authApi, clientsApi, campaignsApi } from "@/lib/api";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useJobStatus } from "@/hooks/useJobStatus";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Skeleton } from "@/components/ui/Skeleton";
import { Input, BrainDumpInput } from "@/components/ui/Input";
import { TagChip } from "@/components/ui/TagChip";
import { VoiceQuestionnaire } from "@/components/clients/VoiceQuestionnaire";
import { VoiceBrainDump } from "@/components/campaigns/VoiceBrainDump";
import { ProgressIndicator } from "./ProgressIndicator";
import { StepActions } from "./StepActions";
import { OnboardingPlatformStep } from "./OnboardingPlatformStep";
import { defaultClientName, isPlanRefusal } from "./onboardingHelpers";
import type { ExpandedBrandVoiceProfile, BrandVoiceCadence } from "@/lib/types";

type OnboardingStep = 1 | 2 | 3 | 4;
type Step2View = "in-progress" | "questionnaire" | "review" | "failed";
/** Where the running brand voice job came from: the website (step 1) or the questionnaire. */
type JobSource = "website" | "questionnaire";

const MAX_BRAIN_DUMP = 10_000;
const MIN_BRAIN_DUMP = 20;
const MIN_NOTES_REASON = "At least 20 characters.";
const DRAFT_STORAGE_KEY = "onboarding_brain_dump_draft";
const DRAFT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000; // 7 days
const NOT_SAVED = "Your progress was not saved. Try again.";

// ── Step heading ───────────────────────────────────────────────────────────────
// One H1 per step. Focus moves here on every step change (tabIndex -1), so a
// screen reader announces the new step.
interface StepHeadingProps {
  title: string;
  children?: ReactNode;
}

const StepHeading = forwardRef<HTMLHeadingElement, StepHeadingProps>(function StepHeading(
  { title, children },
  ref
) {
  return (
    <div className="mb-6">
      <h1
        ref={ref}
        tabIndex={-1}
        className="mb-2 font-display text-[1.875rem] font-bold leading-[1.15] tracking-[-0.01em] text-ink text-balance focus:outline-none md:text-[2.25rem]"
      >
        {title}
      </h1>
      {children}
    </div>
  );
});

function StepBody({ children }: { children: ReactNode }) {
  return <p className="font-body text-[0.9375rem] leading-[1.6] text-graphite text-pretty">{children}</p>;
}

// ── Voice Proof element (AC: 2) ────────────────────────────────────────────────
interface VoiceProofProps {
  clientId: string;
}

function VoiceProof({ clientId }: VoiceProofProps) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["voice-preview", clientId],
    queryFn: () => clientsApi.voicePreview(clientId),
    retry: false,
    staleTime: Infinity,
  });

  // AC: 2 — generation failure hides the element without blocking the step
  if (isError) return null;

  return (
    <div className="mt-6 border border-ink p-4 shadow-brutal">
      <p className="mb-3 font-body text-label text-graphite">This is how PersonPress will sound as you</p>
      {isLoading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading voice preview">
          <Skeleton className="h-4 w-[90%]" />
          <Skeleton className="h-4 w-3/4" />
        </div>
      ) : data?.preview ? (
        <p className="text-[0.9375rem] leading-[1.65] text-ink text-pretty">{data.preview}</p>
      ) : null}
    </div>
  );
}

// ── Inline brand voice review for Step 2 ──────────────────────────────────────
interface InlineProfileReviewProps {
  bvp: ExpandedBrandVoiceProfile;
  clientId: string;
  onConfirmed: () => void;
}

function InlineProfileReview({ bvp, clientId, onConfirmed }: InlineProfileReviewProps) {
  const [tone, setTone] = useState<string[]>(bvp.tone ?? []);
  const [cadence] = useState<BrandVoiceCadence>(
    bvp.cadence ?? { avg_sentence_length: 0, variation_pattern: "", paragraph_structure: "" }
  );
  const [bannedJargon, setBannedJargon] = useState<string[]>(bvp.banned_jargon ?? []);
  const [newTone, setNewTone] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleConfirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await clientsApi.patch(clientId, {
        brand_voice_profile: { tone, cadence, banned_jargon: bannedJargon },
      });
      onConfirmed();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "The brand voice was not saved. Try again.");
    } finally {
      setSaving(false);
    }
  };

  const addTone = () => {
    const t = newTone.trim();
    if (t && !tone.includes(t)) setTone((p) => [...p, t]);
    setNewTone("");
  };

  return (
    <div>
      <p className="mb-3 font-body text-label text-ink">Tone</p>
      <div className="mb-3 flex flex-wrap">
        {tone.map((tag) => (
          <TagChip key={tag} label={tag} onRemove={() => setTone((p) => p.filter((t) => t !== tag))} />
        ))}
      </div>
      <div className="mb-6 flex items-center gap-2">
        <Input
          value={newTone}
          onChange={(e) => setNewTone(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), addTone())}
          placeholder="Add a tone word"
          className="max-w-[200px]"
          aria-label="New tone word"
        />
        <Button variant="secondary" size="sm" type="button" onClick={addTone}>
          Add
        </Button>
      </div>

      <p className="mb-2 font-body text-label text-ink">Cadence</p>
      <p className="mb-6 text-sm text-ink">
        Average sentence length: {cadence.avg_sentence_length} words
        {cadence.variation_pattern ? `. ${cadence.variation_pattern}` : ""}
      </p>

      {bannedJargon.length > 0 && (
        <>
          <p className="mb-2 font-body text-label text-ink">Words to avoid</p>
          <div className="mb-6 flex flex-wrap">
            {bannedJargon.map((tag) => (
              <TagChip key={tag} label={tag} onRemove={() => setBannedJargon((p) => p.filter((t) => t !== tag))} />
            ))}
          </div>
        </>
      )}

      {/* Voice proof element (AC: 2) */}
      <VoiceProof clientId={clientId} />

      {error && (
        <InlineAlert tone="danger" className="mt-4">
          {error}
        </InlineAlert>
      )}

      <Button onClick={handleConfirm} loading={saving} loadingLabel="Saving" type="button" className="mt-6">
        Confirm brand voice
      </Button>
    </div>
  );
}

// ── Step 2 content ─────────────────────────────────────────────────────────────
interface Step2ContentProps {
  view: Step2View;
  jobId: string | null;
  jobSource: JobSource;
  clientId: string;
  websiteUrl: string;
  errorDetails: string | null;
  headingRef: React.Ref<HTMLHeadingElement>;
  onStep2Complete: () => void;
  onJobStarted: (jobId: string) => void;
}

function Step2Content({
  view,
  jobId,
  jobSource,
  clientId,
  websiteUrl,
  errorDetails,
  headingRef,
  onStep2Complete,
  onJobStarted,
}: Step2ContentProps) {
  const { job } = useJobStatus(jobId);
  const [currentView, setCurrentView] = useState<Step2View>(view);
  const [bvp, setBvp] = useState<ExpandedBrandVoiceProfile | null>(null);
  // Set when the questionnaire starts a job in this view.
  const [questionnaireStarted, setQuestionnaireStarted] = useState(false);
  const building =
    questionnaireStarted || jobSource === "questionnaire" || !websiteUrl || job?.status === "in_progress";

  useEffect(() => {
    setCurrentView(view);
  }, [view]);

  // Resume straight into review (saved step 2, profile already extracted): no
  // job to poll, so load the profile here; fall back to the questionnaire.
  useEffect(() => {
    if (currentView !== "review" || bvp) return;
    let cancelled = false;
    clientsApi
      .get(clientId)
      .then((client) => {
        if (cancelled) return;
        if (client.brand_voice_profile) {
          setBvp(client.brand_voice_profile);
        } else {
          setCurrentView("questionnaire");
        }
      })
      .catch(() => {
        if (!cancelled) setCurrentView("questionnaire");
      });
    return () => {
      cancelled = true;
    };
  }, [currentView, bvp, clientId]);

  useEffect(() => {
    if (!job) return;
    if (job.status === "completed" || job.status === "complete") {
      clientsApi
        .get(clientId)
        .then((client) => {
          if (client.brand_voice_profile) {
            setBvp(client.brand_voice_profile);
            setCurrentView("review");
          } else {
            setCurrentView("questionnaire");
          }
        })
        .catch(() => setCurrentView("questionnaire"));
    } else if (job.status === "failed") {
      if (job.error_details === "no_content") {
        setCurrentView("questionnaire");
      } else {
        setCurrentView("failed");
      }
    }
  }, [job, clientId]);

  // AC: 3 — Scrape failure explanation copy (quiet single line above questionnaire)
  const scrapeExplanation = useMemo(() => {
    if (currentView !== "questionnaire") return null;
    const reason = errorDetails ?? job?.error_details ?? "";
    if (!reason) return null;
    if (reason === "no_content") {
      return "We could not read enough text from your site, so we will ask a few quick questions instead.";
    }
    return "We could not finish reading your site, so we will ask a few quick questions instead.";
  }, [currentView, errorDetails, job?.error_details]);

  if (currentView === "in-progress") {
    const statusText = building ? "Building the brand voice..." : `Reading ${websiteUrl}...`;
    return (
      <StepHeading ref={headingRef} title="Your brand voice">
        <p role="status" className="flex items-center gap-2 font-mono text-sm text-graphite">
          <Loader2 className="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
          {statusText}
        </p>
      </StepHeading>
    );
  }

  if (currentView === "questionnaire" || currentView === "failed") {
    return (
      <>
        <StepHeading ref={headingRef} title="Your brand voice">
          <StepBody>Answer a few questions so PersonPress can write like you.</StepBody>
        </StepHeading>
        <OnboardingCard>
          {currentView === "failed" ? (
            <div>
              <p className="mb-4 text-sm text-graphite text-pretty">
                We could not finish reading your site, so we will ask a few quick questions instead.
              </p>
              <Button type="button" onClick={() => setCurrentView("questionnaire")}>
                Answer the questions
              </Button>
            </div>
          ) : (
            <div>
              {scrapeExplanation && <p className="mb-4 text-sm text-graphite text-pretty">{scrapeExplanation}</p>}
              <VoiceQuestionnaire
                clientId={clientId}
                showStepCounter={false}
                onJobStarted={(jId) => {
                  onJobStarted(jId);
                  setQuestionnaireStarted(true);
                  setCurrentView("in-progress");
                }}
              />
            </div>
          )}
        </OnboardingCard>
      </>
    );
  }

  // Review (the profile may still be loading).
  return (
    <>
      <StepHeading ref={headingRef} title="Your brand voice">
        <StepBody>Check the brand voice, then confirm it.</StepBody>
      </StepHeading>
      {bvp && (
        <OnboardingCard>
          <InlineProfileReview bvp={bvp} clientId={clientId} onConfirmed={onStep2Complete} />
        </OnboardingCard>
      )}
    </>
  );
}

// ── Card wrapper ───────────────────────────────────────────────────────────────
// Defined outside OnboardingFlow so React does not treat it as a new component
// type on every parent re-render (which would remount children and lose focus).
function OnboardingCard({ children }: { children: ReactNode }) {
  return <div className="w-full border border-border bg-white p-6 md:p-8">{children}</div>;
}

// ── Draft persistence helpers (AC: 5, story 3-18 pattern) ─────────────────────
function readDraft(): { text: string; savedAt: number } | null {
  try {
    const raw = localStorage.getItem(DRAFT_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { text: string; savedAt: number };
    if (typeof parsed.text !== "string" || typeof parsed.savedAt !== "number") return null;
    if (isNaN(parsed.savedAt)) return null;
    if (parsed.savedAt > Date.now()) {
      // future timestamp (clock skew or tampering) -- treat as expired
      localStorage.removeItem(DRAFT_STORAGE_KEY);
      return null;
    }
    if (Date.now() - parsed.savedAt > DRAFT_MAX_AGE_MS) {
      localStorage.removeItem(DRAFT_STORAGE_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function saveDraft(text: string) {
  try {
    localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify({ text, savedAt: Date.now() }));
  } catch {
    // storage unavailable -- fail silently
  }
}

// Remembers which client this onboarding run created so resume picks it even
// when the user has several clients (the clients list is ordered by name).
const RESUME_CLIENT_KEY = "onboarding_resume_client_id";

function rememberResumeClientId(id: string) {
  try {
    localStorage.setItem(RESUME_CLIENT_KEY, id);
  } catch {
    // storage unavailable -- resume falls back to the last listed client
  }
}

function readResumeClientId(): string | null {
  try {
    return localStorage.getItem(RESUME_CLIENT_KEY);
  } catch {
    return null;
  }
}

function clearResumeClientId() {
  try {
    localStorage.removeItem(RESUME_CLIENT_KEY);
  } catch {
    // noop
  }
}

function clearDraft() {
  try {
    localStorage.removeItem(DRAFT_STORAGE_KEY);
  } catch {
    // noop
  }
}

interface CreatedClient {
  name: string;
  website_url: string | null;
}

/** A Client refusal on step 1: the message, and whether it is a plan or limit refusal. */
interface Step1Problem {
  message: string;
  plan: boolean;
}

// ── Main OnboardingFlow ────────────────────────────────────────────────────────
interface OnboardingFlowProps {
  /** Saved step from the session JWT, forwarded by the server component via x-onboarding-step header. */
  initialStep?: number | null;
  /** Where to go when onboarding is finished, instead of the Dashboard or the new Campaign. */
  returnPath?: string | null;
}

export function OnboardingFlow({ initialStep, returnPath }: OnboardingFlowProps = {}) {
  const router = useRouter();
  // Clamp initialStep to valid range 1-4; fall back to 1 if absent or out of range.
  const clampedInitial = initialStep != null && initialStep >= 1 && initialStep <= 4
    ? (initialStep as OnboardingStep)
    : 1;
  const [step, setStep] = useState<OnboardingStep>(clampedInitial);

  // Step 1 state
  const [clientName, setClientName] = useState("");
  const [websiteUrl, setWebsiteUrl] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [step1Loading, setStep1Loading] = useState(false);
  const [step1Problem, setStep1Problem] = useState<Step1Problem | null>(null);

  // Step 2 state
  const [createdClientId, setCreatedClientId] = useState<string | null>(null);
  const [createdClient, setCreatedClient] = useState<CreatedClient | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobSource, setJobSource] = useState<JobSource>("website");
  const [step2View, setStep2View] = useState<Step2View>("questionnaire");
  const [step2ErrorDetails, setStep2ErrorDetails] = useState<string | null>(null);

  // Step 3 state (notes)
  const [brainDump, setBrainDump] = useState("");
  const [showRestoreBanner, setShowRestoreBanner] = useState(false);
  const draftSaveTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const userHasTypedRef = useRef(false);
  const brainDumpTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const linkCount = useMemo(
    () => (brainDump.match(/https?:\/\/[^\s]+/g) ?? []).length,
    [brainDump]
  );
  const [tipsOpen, setTipsOpen] = useState(false);
  const tipsToggleId = useId();
  const tipsPanelId = useId();
  const [step3Loading, setStep3Loading] = useState(false);
  const [step3Error, setStep3Error] = useState<{ message: string; plan: boolean } | null>(null);
  // The notes that wrote the Campaign: going Back to step 3 and on again with
  // the same notes continues instead of writing a second Campaign.
  const [submittedNotes, setSubmittedNotes] = useState<string | null>(null);

  // Step 4 state (platform connection)
  const [oauthReturnError, setOauthReturnError] = useState<string | null>(null);
  const [campaignIdForNav, setCampaignIdForNav] = useState<string | null>(null);
  const [campaignJobIdForNav, setCampaignJobIdForNav] = useState<string | null>(null);

  // Global complete-onboarding error and the Finish later guard
  const [completeError, setCompleteError] = useState<string | null>(null);
  const [finishing, setFinishing] = useState(false);
  const finishingRef = useRef(false);

  const activeClientId = useClientStore((s) => s.activeClientId);

  const nameInputRef = useRef<HTMLInputElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  // TanStack Query: load clients list (RSC rule -- all data fetching in client components via TanStack Query)
  // Hydrates createdClientId on resume so step 2+ can continue with an existing client.
  const { isSuccess: clientsQuerySuccess, isError: clientsQueryError, data: clientsQueryData } = useQuery({
    queryKey: ["clients-onboarding"],
    queryFn: async () => {
      const result = await clientsApi.list();
      if (result.clients.length > 0 && !createdClientId) {
        // The list is ordered by name, not creation time, so prefer the client this
        // onboarding run created (remembered at Step 1), else the last listed one.
        const rememberedId = readResumeClientId();
        const resumed =
          result.clients.find((c) => c.id === rememberedId) ??
          result.clients[result.clients.length - 1];
        setCreatedClientId(resumed.id);
        if (resumed.name) {
          setCreatedClient({ name: resumed.name, website_url: resumed.website_url ?? null });
        }
        // Saved step 2 with a client whose profile is already extracted resumes
        // at the profile review instead of an empty questionnaire (AC 1 edge case).
        if (resumed.brand_voice_profile_status === "ready") {
          setStep2View("review");
        }
      }
      return result;
    },
    staleTime: 60_000,
    // Only run on mount (don't re-run if user is mid-onboarding and createdClientId is set)
    enabled: !createdClientId,
  });

  // Back on step 1 after an OAuth return: only the Client id is known, so read
  // its name and website to show them.
  const { data: fetchedClient } = useQuery({
    queryKey: ["onboarding-client", createdClientId],
    queryFn: () => clientsApi.get(createdClientId!),
    enabled: step === 1 && !!createdClientId && !createdClient,
    staleTime: 60_000,
  });
  const shownClient: CreatedClient | null =
    createdClient ??
    (fetchedClient && typeof fetchedClient.name === "string"
      ? { name: fetchedClient.name, website_url: fetchedClient.website_url ?? null }
      : null);

  // Guard: if the clients query settled with an empty list while we're mid-onboarding,
  // fall back to Step 1 so the user isn't stuck on a blank screen (AC 1 resume edge case).
  useEffect(() => {
    if (
      clientsQuerySuccess &&
      clientsQueryData?.clients.length === 0 &&
      !createdClientId &&
      step >= 2
    ) {
      setStep(1);
    }
  }, [clientsQuerySuccess, clientsQueryData, createdClientId, step]);

  // Focus name input on mount
  useEffect(() => {
    nameInputRef.current?.focus();
  }, []);

  // Focus moves to the step's H1 on every step change (not on first load,
  // where step 1 focuses the Client name field).
  const shownStepRef = useRef<OnboardingStep>(step);
  useEffect(() => {
    if (shownStepRef.current === step) return;
    shownStepRef.current = step;
    headingRef.current?.focus();
  }, [step]);

  // OAuth return detection -- runs once on mount
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const oauthSuccess = params.get("success");
    const oauthError = params.get("error");
    if (!oauthSuccess && !oauthError) return; // not an OAuth redirect
    const savedClientId = sessionStorage.getItem("onboarding_client_id");
    if (!savedClientId) return; // not from our OAuth flow

    // Restore campaign context for final redirect (AC: 6)
    const savedCampaignId = sessionStorage.getItem("onboarding_campaign_id");
    const savedCampaignJobId = sessionStorage.getItem("onboarding_job_id");

    // Clean up
    sessionStorage.removeItem("onboarding_client_id");
    sessionStorage.removeItem("onboarding_campaign_id");
    sessionStorage.removeItem("onboarding_job_id");
    window.history.replaceState({}, "", "/onboarding");

    setCreatedClientId(savedClientId);
    setStep2View("questionnaire"); // safe default
    if (savedCampaignId) setCampaignIdForNav(savedCampaignId);
    if (savedCampaignJobId) setCampaignJobIdForNav(savedCampaignJobId);

    // Prefer error over success when both are present (degenerate OAuth response)
    setOauthReturnError(oauthError ? oauthError : null);
    setStep(4);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Guard: if step >= 3 (notes or platform) but no client yet, fall back to step 1.
  // A client is required before any content-creation step. On a resume the client
  // is hydrated by the clients query, so wait for it to settle before deciding;
  // checking on mount always bounced a saved step 3 or 4 back to step 1.
  const clientsQuerySettled = clientsQuerySuccess || clientsQueryError;
  useEffect(() => {
    if (step >= 3 && !createdClientId && !activeClientId && clientsQuerySettled) {
      setStep(1);
    }
  }, [step, createdClientId, activeClientId, clientsQuerySettled]);

  // Draft restore check when step 3 (notes) first renders
  useEffect(() => {
    if (step !== 3) return;
    if (userHasTypedRef.current) return; // user already typed, don't clobber
    const draft = readDraft();
    if (draft && draft.text && !brainDump) {
      setShowRestoreBanner(true);
    }
  }, [step]); // eslint-disable-line react-hooks/exhaustive-deps

  // A debounced draft save still pending when the draft is cleared (fast submit
  // after typing) would write the draft back and offer a stale restore later.
  const cancelPendingDraftSave = useCallback(() => {
    if (draftSaveTimeoutRef.current) {
      clearTimeout(draftSaveTimeoutRef.current);
      draftSaveTimeoutRef.current = null;
    }
  }, []);

  useEffect(() => cancelPendingDraftSave, [cancelPendingDraftSave]);

  // ── Step persistence fire-and-forget ──────────────────────────────────────
  // Persists the step the user is ENTERING, which is where a returning user
  // resumes. Persisting the step just finished made a reload after Step 1
  // reopen the client form and create a duplicate client. Back does not
  // persist: a reload resumes at the furthest step reached.
  const persistStep = useCallback((s: number) => {
    authApi.patchOnboardingStep(s).catch(() => {
      // fire-and-forget: failure never blocks UI
    });
  }, []);

  const goTo = useCallback(
    (s: OnboardingStep, persist: boolean) => {
      setCompleteError(null);
      if (persist) persistStep(s);
      setStep(s);
    },
    [persistStep]
  );

  // ── Finish onboarding and leave ───────────────────────────────────────────
  // Invariant: a user can NEVER be stuck with onboarding_completed=false and no path forward.
  const finishOnboarding = useCallback(
    async (destination: string): Promise<boolean> => {
      setCompleteError(null);
      try {
        await authApi.completeOnboarding();
      } catch {
        setCompleteError(NOT_SAVED);
        return false;
      }
      cancelPendingDraftSave();
      clearDraft();
      clearResumeClientId();
      try {
        sessionStorage.removeItem("onboarding_campaign_id");
        sessionStorage.removeItem("onboarding_job_id");
      } catch {
        // noop
      }
      // A plan that refuses a Client comes first: agents could do nothing without it.
      router.push(destination === CHOOSE_PLAN_HREF ? destination : (returnPath ?? destination));
      return true;
    },
    [router, cancelPendingDraftSave, returnPath]
  );

  /** Runs one Finish later at a time. */
  const runFinishing = useCallback(async (work: () => Promise<void>) => {
    if (finishingRef.current) return;
    finishingRef.current = true;
    setFinishing(true);
    try {
      await work();
    } finally {
      finishingRef.current = false;
      setFinishing(false);
    }
  }, []);

  // ── Step 1 Finish later: a default Client, then the Dashboard ─────────────
  const handleFinishLaterStep1 = () =>
    runFinishing(async () => {
      setStep1Problem(null);
      if (!createdClientId) {
        // The clients query hydrates an existing Client; until it has settled,
        // creating one here could make a second Client.
        if (clientsQueryError) {
          setStep1Problem({
            message: "Your Clients did not load, so no Client was created. Refresh the page and try again.",
            plan: false,
          });
          return;
        }
        if (!clientsQuerySuccess) return;
        let email: string | null = null;
        try {
          email = (await accountApi.getMe()).email;
        } catch {
          // no address: the fallback name is used
        }
        try {
          const client = await clientsApi.create({ name: defaultClientName(email) });
          setCreatedClientId(client.id);
          setCreatedClient({ name: client.name, website_url: client.website_url ?? null });
          rememberResumeClientId(client.id);
        } catch (err) {
          if (isPlanRefusal(err)) {
            // The plan refuses a Client: finish onboarding anyway and open the
            // plans (the proxy sends /account back to /onboarding until then).
            setStep1Problem({ message: err.message, plan: true });
            await finishOnboarding(CHOOSE_PLAN_HREF);
            return;
          }
          setStep1Problem({ message: "The Client was not created. Try again.", plan: false });
          return;
        }
      }
      await finishOnboarding("/dashboard");
    });

  // ── See plans inside onboarding: finish onboarding first, then open the plans
  const handleSeePlans = () =>
    runFinishing(async () => {
      await finishOnboarding(CHOOSE_PLAN_HREF);
    });

  // ── Step 2 and 3 Finish later: the Dashboard with the first Campaign nudge ─
  const handleFinishLaterNudge = () =>
    runFinishing(async () => {
      await finishOnboarding("/dashboard?nudge=true");
    });

  // ── Step 4: the shipped finish, to the Campaign when there is one ──────────
  const completeAndNavigate = useCallback(
    () =>
      runFinishing(async () => {
        const destination =
          campaignIdForNav && campaignJobIdForNav
            ? `/campaigns/${campaignIdForNav}?job_id=${campaignJobIdForNav}`
            : "/dashboard";
        await finishOnboarding(destination);
      }),
    [runFinishing, finishOnboarding, campaignIdForNav, campaignJobIdForNav]
  );

  // ── Step 1 submit ──────────────────────────────────────────────────────────
  const handleStep1Submit = async () => {
    if (!clientName.trim()) {
      setNameError("Enter the Client name.");
      nameInputRef.current?.focus();
      return;
    }
    setNameError(null);
    setStep1Loading(true);
    setStep1Problem(null);
    try {
      const client = await clientsApi.create({
        name: clientName.trim(),
        website_url: websiteUrl.trim() || undefined,
      });
      setCreatedClientId(client.id);
      setCreatedClient({ name: client.name ?? clientName.trim(), website_url: client.website_url ?? (websiteUrl.trim() || null) });
      rememberResumeClientId(client.id);

      if (websiteUrl.trim() && client.job_id) {
        setJobId(client.job_id);
        setJobSource("website");
        setStep2View("in-progress");
        setStep2ErrorDetails(null);
      } else {
        setJobId(null);
        setStep2View("questionnaire");
        setStep2ErrorDetails(null);
      }
      goTo(2, true);
    } catch (err: unknown) {
      setStep1Problem(
        isPlanRefusal(err)
          ? { message: err.message, plan: true }
          : { message: err instanceof Error ? err.message : "The Client was not created. Try again.", plan: false }
      );
    } finally {
      setStep1Loading(false);
    }
  };

  // ── Step 2 complete ────────────────────────────────────────────────────────
  const handleStep2Complete = () => {
    // Back from step 3 shows the confirmed brand voice, not the questions again.
    setStep2View("review");
    goTo(3, true);
  };

  const handleStep2JobStarted = (jId: string) => {
    setJobId(jId);
    setJobSource("questionnaire");
    setStep2View("in-progress");
  };

  // ── Notes change with debounced draft save (AC: 5) ────────────────────────
  const handleBrainDumpChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const value = e.target.value;
    if (value.length > MAX_BRAIN_DUMP) return;
    userHasTypedRef.current = true;
    setBrainDump(value);
    setShowRestoreBanner(false); // hide banner once user starts typing

    if (draftSaveTimeoutRef.current) clearTimeout(draftSaveTimeoutRef.current);
    draftSaveTimeoutRef.current = setTimeout(() => saveDraft(value), 600);
  };

  // ── Restore draft ─────────────────────────────────────────────────────────
  const handleRestoreDraft = () => {
    const draft = readDraft();
    if (draft) {
      setBrainDump(draft.text);
      userHasTypedRef.current = true;
    }
    setShowRestoreBanner(false);
  };

  // ── Voice recording transcript appended at cursor (AC: 4) ─────────────────
  const handleVoiceTranscript = useCallback((transcript: string) => {
    if (!transcript.trim()) return; // 20-7 empty-transcript guard
    setBrainDump((prev) => {
      const ta = brainDumpTextareaRef.current;
      if (ta) {
        const start = ta.selectionStart ?? prev.length;
        const separator = prev && !prev.endsWith(" ") && !prev.endsWith("\n") ? " " : "";
        return (prev.slice(0, start) + separator + transcript + prev.slice(start)).slice(0, MAX_BRAIN_DUMP);
      }
      const separator = prev && !prev.endsWith(" ") && !prev.endsWith("\n") ? " " : "";
      return (prev + separator + transcript).slice(0, MAX_BRAIN_DUMP);
    });
    userHasTypedRef.current = true;
    setShowRestoreBanner(false);
  }, []);

  const notesUnchangedSinceCampaign =
    !!campaignIdForNav && submittedNotes !== null && submittedNotes === brainDump;

  // ── Step 3 submit (notes -- Campaign creation fires here) ─────────────────
  // NOTE: completeOnboarding does NOT fire here (user still has Step 4 to complete)
  const handleStep3Submit = async () => {
    if (step3Loading || brainDump.length < MIN_BRAIN_DUMP) return;
    if (notesUnchangedSinceCampaign) {
      goTo(4, true);
      return;
    }
    setStep3Error(null);

    // Step 3 only renders with a Client, so one is always here.
    const clientId = createdClientId ?? activeClientId;
    if (!clientId) return;

    setStep3Loading(true);
    try {
      const { campaign_id, job_id } = await campaignsApi.create({
        client_id: clientId,
        brain_dump: brainDump,
      });
      // Store for the final redirect from Step 4
      setCampaignIdForNav(campaign_id);
      setCampaignJobIdForNav(job_id);
      setSubmittedNotes(brainDump);
      // Persist in sessionStorage so OAuth return can recover campaign context
      try {
        sessionStorage.setItem("onboarding_campaign_id", campaign_id);
        sessionStorage.setItem("onboarding_job_id", job_id);
      } catch {
        // storage unavailable -- redirect will fall back to /dashboard
      }
      cancelPendingDraftSave();
      clearDraft(); // AC 5: clear draft on successful campaign creation
      goTo(4, true);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Something went wrong.";
      const plan =
        isPlanRefusal(err) || (err instanceof APIError && err.code === "CAMPAIGN_LIMIT_EXCEEDED");
      setStep3Error({ message: `The Campaign was not started. ${message}`, plan });
    } finally {
      setStep3Loading(false);
    }
  };

  // ── Keyboard handlers ──────────────────────────────────────────────────────
  const handleBrainDumpKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
    }
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      if (brainDump.length >= MIN_BRAIN_DUMP) handleStep3Submit();
    }
  };

  const seePlansAction = {
    type: "button" as const,
    children: "See plans",
    loading: finishing,
    onClick: handleSeePlans,
  };

  const completeErrorAlert = completeError ? (
    <InlineAlert tone="danger" className="mt-4">
      {completeError}
    </InlineAlert>
  ) : null;

  // ══════════════════════════════════════════════════════════════════════════
  // STEP 1
  // ══════════════════════════════════════════════════════════════════════════
  if (step === 1) {
    return (
      <div className="w-full max-w-lg">
        <ProgressIndicator step={1} />
        <StepHeading ref={headingRef} title="Who are you writing for?">
          <StepBody>A Client is the brand you publish for. Start with yours.</StepBody>
        </StepHeading>

        <OnboardingCard>
          {createdClientId ? (
            // The Client exists (Back from step 2, or a resume): show it, no second create.
            <div>
              <p className="mb-1 font-body text-label text-graphite">Your Client</p>
              <p className="font-body text-base font-semibold text-ink break-words">
                {shownClient?.name ?? "Your Client is created."}
              </p>
              {shownClient?.website_url && (
                <p className="mt-1 text-sm text-graphite break-all">{shownClient.website_url}</p>
              )}
              <Button type="button" fullWidth className="mt-8" onClick={() => goTo(2, true)}>
                Continue
              </Button>
            </div>
          ) : (
            <div>
              <Field id="client-name" label="Client name" required error={nameError} className="mb-6">
                <Input
                  ref={nameInputRef}
                  value={clientName}
                  onChange={(e) => {
                    setClientName(e.target.value);
                    if (nameError) setNameError(null);
                  }}
                  placeholder="Your brand or company name"
                  autoComplete="organization"
                />
              </Field>

              <Field
                id="website-url"
                label="Website URL"
                hint="Recommended. PersonPress reads it to learn the brand voice."
                className="mb-8"
              >
                <Input
                  type="url"
                  value={websiteUrl}
                  onChange={(e) => setWebsiteUrl(e.target.value)}
                  placeholder="https://yoursite.com"
                  autoComplete="url"
                />
              </Field>

              <Button
                type="button"
                onClick={handleStep1Submit}
                loading={step1Loading}
                loadingLabel="Creating"
                fullWidth
              >
                Create client and read its voice
              </Button>
            </div>
          )}

          {step1Problem && (
            <InlineAlert
              tone="danger"
              className="mt-4"
              action={step1Problem.plan ? seePlansAction : undefined}
            >
              {step1Problem.message}
            </InlineAlert>
          )}
          {completeErrorAlert}
        </OnboardingCard>

        <StepActions
          onFinishLater={handleFinishLaterStep1}
          // Waits for the clients query, so Finish later never makes a second Client.
          finishing={finishing || (!createdClientId && !clientsQuerySettled)}
        />
      </div>
    );
  }

  // ══════════════════════════════════════════════════════════════════════════
  // STEP 2
  // ══════════════════════════════════════════════════════════════════════════
  if (step === 2 && !createdClientId) return null;

  if (step === 2 && createdClientId) {
    return (
      <div className="w-full max-w-lg">
        <ProgressIndicator step={2} />
        <Step2Content
          view={step2View}
          jobId={jobId}
          jobSource={jobSource}
          clientId={createdClientId}
          websiteUrl={websiteUrl || createdClient?.website_url || ""}
          errorDetails={step2ErrorDetails}
          headingRef={headingRef}
          onStep2Complete={handleStep2Complete}
          onJobStarted={handleStep2JobStarted}
        />
        {completeErrorAlert}
        <StepActions
          onBack={() => goTo(1, false)}
          onSkip={() => goTo(3, true)}
          onFinishLater={handleFinishLaterNudge}
          finishing={finishing}
        />
      </div>
    );
  }

  // ══════════════════════════════════════════════════════════════════════════
  // STEP 3 -- Notes
  // ══════════════════════════════════════════════════════════════════════════
  if (step === 3) {
    const clientId = createdClientId ?? activeClientId;
    if (!clientId) return null; // brief flash until guard useEffect resolves
    const belowMinimum = brainDump.length < MIN_BRAIN_DUMP;
    return (
      <div className="w-full max-w-lg">
        <ProgressIndicator step={3} />
        <StepHeading ref={headingRef} title="What's on your mind this week?">
          <StepBody>
            Paste anything: bullet points, half-formed thoughts, a topic title. PersonPress writes the rest.
          </StepBody>
        </StepHeading>

        <OnboardingCard>
          {/* Restore draft banner (AC: 5, 3-18 pattern) */}
          {showRestoreBanner && (
            <div className="mb-4 flex items-center justify-between gap-2 border border-border bg-paper p-3">
              <p className="text-sm text-graphite">You have saved notes. Restore them?</p>
              <div className="flex shrink-0 items-center gap-2">
                <Button type="button" variant="quiet" size="sm" onClick={handleRestoreDraft}>
                  Restore
                </Button>
                <Button
                  type="button"
                  variant="quiet"
                  size="sm"
                  onClick={() => setShowRestoreBanner(false)}
                  aria-label="Dismiss the saved notes"
                >
                  Dismiss
                </Button>
              </div>
            </div>
          )}

          {/* Voice recorder (AC: 4 -- VoiceBrainDump reused from campaigns, identical behavior) */}
          <div className="mb-3">
            <VoiceBrainDump onTranscript={handleVoiceTranscript} />
          </div>

          <Field
            id="brain-dump"
            label="Your notes"
            hint={MIN_NOTES_REASON}
            counter={{ value: brainDump.length, max: MAX_BRAIN_DUMP }}
            className="mb-2"
          >
            <BrainDumpInput
              ref={brainDumpTextareaRef}
              value={brainDump}
              onChange={handleBrainDumpChange}
              onKeyDown={handleBrainDumpKeyDown}
              placeholder={`e.g. "I ran a 90-day test comparing 3 LinkedIn posting strategies, daily tips vs. 3x storytelling vs. 2x case studies. Case studies drove 4x more DMs. Most people post daily tips because it feels safe. Here's what I found and why I switched..."`}
              className="min-h-[200px] border-b border-border focus:border-b-2 focus:border-ink"
              maxLength={MAX_BRAIN_DUMP}
            />
          </Field>
          <div aria-live="polite" aria-atomic="true">
            {brainDump.length > 0 && brainDump.length < 150 && (
              <p className="mt-1 flex items-center gap-1 text-xs text-graphite">
                <Lightbulb size={12} aria-hidden="true" />
                Tip: include a specific number, personal outcome, or named tool for best results.
              </p>
            )}
          </div>
          <div aria-live="polite" aria-atomic="true">
            {linkCount > 0 && (
              <p className="mt-1 flex items-center gap-1 text-xs text-graphite">
                <LinkIcon size={12} aria-hidden="true" />
                {linkCount === 1 ? "1 link found" : `${linkCount} links found`}, cited in your article
              </p>
            )}
          </div>
          <div className="mt-2">
            <button
              id={tipsToggleId}
              type="button"
              onClick={() => setTipsOpen(!tipsOpen)}
              aria-expanded={tipsOpen}
              aria-controls={tipsPanelId}
              className="flex min-h-[44px] items-center gap-1 px-2 py-0 text-xs text-graphite transition-colors duration-150 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
            >
              {tipsOpen ? <ChevronUp size={12} aria-hidden="true" /> : <ChevronDown size={12} aria-hidden="true" />}
              {tipsOpen ? "Hide tips" : "Tips for better results"}
            </button>
            <div
              id={tipsPanelId}
              role="region"
              aria-labelledby={tipsToggleId}
              className={`grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none ${
                tipsOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
              }`}
            >
              <div className="overflow-hidden">
                <ul role="list" className="mt-2 list-none space-y-2 border border-border bg-paper p-3 text-sm text-graphite">
                  <li>
                    Start with a specific number, date, or outcome:{" "}
                    <code className="bg-paper-deep px-1 font-mono text-xs">I increased conversion 28% in 6 weeks</code>
                  </li>
                  <li>
                    Mention tools or platforms by name:{" "}
                    <code className="bg-paper-deep px-1 font-mono text-xs">We switched from Mailchimp to ConvertKit</code>
                  </li>
                  <li>
                    Use first-person: <code className="bg-paper-deep px-1 font-mono text-xs">I found</code>,{" "}
                    <code className="bg-paper-deep px-1 font-mono text-xs">I tested</code>,{" "}
                    <code className="bg-paper-deep px-1 font-mono text-xs">my client saw</code>
                  </li>
                  <li>Describe the before and after, or the problem you solved</li>
                </ul>
              </div>
            </div>
          </div>

          {step3Error && (
            <InlineAlert
              tone="danger"
              className="mt-4"
              action={step3Error.plan ? seePlansAction : undefined}
            >
              {step3Error.message}
            </InlineAlert>
          )}


          {completeErrorAlert}

          <div className="mt-6">
            <Button
              type="button"
              onClick={handleStep3Submit}
              loading={step3Loading}
              loadingLabel="Starting"
              disabledReason={belowMinimum ? MIN_NOTES_REASON : undefined}
              fullWidth
            >
              {notesUnchangedSinceCampaign ? "Continue" : "Write my first Campaign"}
            </Button>
          </div>
        </OnboardingCard>

        <StepActions
          onBack={() => goTo(2, false)}
          onSkip={() => goTo(4, true)}
          onFinishLater={handleFinishLaterNudge}
          finishing={finishing}
        />
      </div>
    );
  }

  // ══════════════════════════════════════════════════════════════════════════
  // STEP 4 -- Platform connection, framed as "Publish what you just made"
  // ══════════════════════════════════════════════════════════════════════════
  if (step === 4 && !createdClientId && !activeClientId) return null; // brief flash until guard effect fires

  if (step === 4 && (createdClientId || activeClientId)) {
    const clientId = (createdClientId ?? activeClientId)!;
    const hasCampaign = !!(campaignIdForNav && campaignJobIdForNav);

    return (
      <div className="w-full max-w-lg">
        <ProgressIndicator step={4} />
        <StepHeading ref={headingRef} title="Publish what you just made">
          <StepBody>
            {hasCampaign
              ? "Your first campaign is generating. Connect a platform to publish it in one click."
              : "Connect a platform so you're ready to publish your first campaign in one click."}
          </StepBody>
        </StepHeading>

        {completeError && (
          <InlineAlert tone="danger" className="mb-4">
            {completeError}
          </InlineAlert>
        )}

        <OnboardingPlatformStep
          clientId={clientId}
          oauthError={oauthReturnError}
          onContinue={completeAndNavigate}
          campaignId={campaignIdForNav}
          campaignJobId={campaignJobIdForNav}
        />

        <StepActions onBack={() => goTo(3, false)} onFinishLater={completeAndNavigate} finishing={finishing} />
      </div>
    );
  }

  return null;
}
