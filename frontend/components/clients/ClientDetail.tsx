"use client";

import { useEffect, useRef, useState } from "react";
import { CircleCheck, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { clientsApi, publishingApi } from "@/lib/api";
import { useJobStatus } from "@/hooks/useJobStatus";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { BrandVoiceProfileStatus, VoiceSample } from "@/lib/types";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { FileUploadPanel } from "@/components/clients/FileUploadPanel";
import {
  UpdateBrandVoiceDialog,
  UPDATE_BRAND_VOICE_ERROR,
} from "@/components/clients/UpdateBrandVoiceDialog";
import type { FileUploadPanelHandle } from "@/components/clients/FileUploadPanel";
import { LowConfidenceBanner } from "@/components/clients/LowConfidenceBanner";
import { ClientDetailTabs } from "@/components/clients/ClientDetailTabs";
import { BrandVoicePreview } from "@/components/clients/BrandVoicePreview";
import { deleteClientConsequences, deletedClientToast } from "@/components/clients/deleteClient";
import { endsAccessBesideOtherClient } from "@/lib/connectionCard";
import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import type { ClientResponse } from "@/lib/types";

const SOURCE_LABELS: Record<VoiceSample["source"], string> = {
  scrape: "Website",
  questionnaire: "Questionnaire",
  transcript: "Voice note",
};

function SampleRow({ sample, onDelete }: { sample: VoiceSample; onDelete: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const deleteRef = useRef<HTMLButtonElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  // The button pressed is replaced: focus moves to the safe choice, then back (2.4.3).
  const focusAfter = useRef<"keep" | "delete" | null>(null);
  useEffect(() => {
    if (focusAfter.current === "keep") keepRef.current?.focus();
    if (focusAfter.current === "delete") deleteRef.current?.focus();
    focusAfter.current = null;
  }, [confirming]);
  const openConfirm = () => {
    focusAfter.current = "keep";
    setConfirming(true);
  };
  const closeConfirm = () => {
    focusAfter.current = "delete";
    setConfirming(false);
  };
  const handleDelete = async () => {
    setDeleting(true);
    try { await onDelete(); } finally { setDeleting(false); setConfirming(false); }
  };
  return (
    <div className="p-4 flex gap-3 items-start">
      <div className="flex-1 min-w-0">
        <span className="inline-block text-xs font-medium text-graphite border border-border px-2 py-0.5 mb-2">
          {SOURCE_LABELS[sample.source] ?? sample.source}
        </span>
        <p className={`text-sm text-ink leading-relaxed whitespace-pre-line break-words ${expanded ? "" : "line-clamp-3"}`}>
          {sample.text}
        </p>
        <Button
          type="button"
          variant="quiet"
          size="sm"
          onClick={() => setExpanded(v => !v)}
          aria-expanded={expanded}
          className="mt-1 -ml-3 text-graphite underline underline-offset-2 hover:text-ink"
        >
          {expanded ? "Show less" : "Show more"}
        </Button>
      </div>
      <div className="shrink-0 flex items-center gap-2">
        {confirming ? (
          <div
            role="group"
            aria-label="Delete this writing sample?"
            className="flex items-center gap-1"
            onKeyDown={(e) => {
              if (e.key === "Escape" && !deleting) {
                e.stopPropagation();
                closeConfirm();
              }
            }}
          >
            <span className="text-xs text-ink" aria-hidden="true">Delete?</span>
            <Button
              type="button"
              variant="quiet"
              size="sm"
              onClick={handleDelete}
              loading={deleting}
              loadingLabel="Deleting"
              className="text-danger underline underline-offset-2"
            >
              Yes
            </Button>
            <Button
              ref={keepRef}
              type="button"
              variant="quiet"
              size="sm"
              onClick={closeConfirm}
              disabled={deleting}
              className="text-graphite underline underline-offset-2 hover:text-ink"
            >
              No
            </Button>
          </div>
        ) : (
          <Button
            ref={deleteRef}
            type="button"
            variant="quiet"
            iconOnly
            iconStart={Trash2}
            onClick={openConfirm}
            aria-label="Delete this writing sample"
            data-sample-delete=""
            className="text-graphite hover:text-danger"
          />
        )}
      </div>
    </div>
  );
}

type VoiceState = "ready" | "building" | "missing";

const VOICE_STATUS: Record<VoiceState, string> = {
  ready: "Ready",
  building: "Building",
  missing: "Not set up yet",
};

/** The brand voice status beside its heading; the words carry it, the icon only repeats it. */
function VoiceStatus({ state }: { state: VoiceState }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-sm text-graphite">
      {state === "ready" && <CircleCheck className="size-4 shrink-0 text-success" aria-hidden="true" />}
      {state === "building" && <Loader2 className="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />}
      {VOICE_STATUS[state]}
    </span>
  );
}

interface Props {
  client: ClientResponse;
}

const secondaryBtn =
  "text-sm border border-ink text-ink px-4 py-2 hover:bg-ink hover:text-white transition-colors rounded-none font-medium";

/** Cycle between two status messages while ingestion is running. */
function useIngestionMessage(domain: string, isIngesting: boolean): string {
  const [phase, setPhase] = useState<0 | 1>(0);

  useEffect(() => {
    if (!isIngesting) {
      setPhase(0);
      return;
    }
    const messages = [
      `Scraping ${domain}...`,
      "Extracting voice profile...",
    ];
    // Switch to second message after 5 s; cycle back after another 5 s
    const id = setInterval(() => {
      setPhase((prev) => (prev === 0 ? 1 : 0) as 0 | 1);
    }, 5000);
    return () => clearInterval(id);
  }, [isIngesting, domain]);

  if (!isIngesting) return "";
  const messages = [`Scraping ${domain}...`, "Extracting voice profile..."];
  return messages[phase];
}

export function ClientDetail({ client }: Props) {
  const router = useRouter();
  const queryClient = useQueryClient();

  // ── Ensure current client is registered in the store ─────────────────────
  useEffect(() => {
    const store = useClientStore.getState();
    const bvpStatus: BrandVoiceProfileStatus = client.job_id
      ? "analyzing"
      : client.brand_voice_profile
        ? "ready"
        : "incomplete";
    const clientData = {
      id: client.id,
      name: client.name,
      website_url: client.website_url,
      brand_voice_profile_status: bvpStatus,
      campaign_count: client.campaign_count,
      brand_voice_profile: client.brand_voice_profile,
    };
    if (!store.clients.some((c) => c.id === client.id)) {
      store.addClient(clientData);
    } else {
      store.updateClient(client.id, clientData);
    }
    store.setActiveClientId(client.id);
  }, [client.id, client.name, client.website_url, client.brand_voice_profile, client.job_id, client.campaign_count]);

  // ── Voice profile local state ────────────────────────────────────────────
  const [hasVoiceProfile, setHasVoiceProfile] = useState(!!client.brand_voice_profile);
  // The profile the preview reads: the server copy, replaced by a refetch when
  // a rebuild completes, and re-seeded when the server copy changes.
  const [voiceProfile, setVoiceProfile] = useState(client.brand_voice_profile);
  const [profileFromServer, setProfileFromServer] = useState(client.brand_voice_profile);
  if (client.brand_voice_profile !== profileFromServer) {
    setProfileFromServer(client.brand_voice_profile);
    setVoiceProfile(client.brand_voice_profile);
  }

  // ── Active job ID ─────────────────────────────────────────────────────────
  const [jobId, setJobId] = useState<string | null>(client.job_id);

  // ── React Query polling via useJobStatus ─────────────────────────────────
  const { job } = useJobStatus(jobId);

  // When job completes: refresh client data and update store with BVP
  useEffect(() => {
    if (!job) return;
    if (job.status === "completed" || job.status === "complete") {
      queryClient.invalidateQueries({ queryKey: ["client", client.id] });
      setHasVoiceProfile(true);
      clientsApi.get(client.id).then((updated) => {
        // The rebuilt brand voice replaces the one on screen (and its preview).
        setVoiceProfile(updated.brand_voice_profile);
        useClientStore.getState().updateClient(client.id, {
          brand_voice_profile_status: "ready",
          brand_voice_profile: updated.brand_voice_profile,
        });
      }).catch(() => {
        // At minimum mark the status ready so campaigns/new shows correctly
        useClientStore.getState().updateClient(client.id, {
          brand_voice_profile_status: "ready",
        });
      });
    }
  }, [job, client.id, queryClient]);

  const isIngesting =
    !!jobId && (!job || job.status === "pending" || job.status === "in_progress");

  const jobFailed = !!job && job.status === "failed";

  // ── Ingestion status domain ───────────────────────────────────────────────
  const [websiteUrl, setWebsiteUrl] = useState(client.website_url ?? "");
  const domain = (() => {
    const url = websiteUrl.trim() || client.website_url || "";
    if (!url) return "";
    try {
      return new URL(url).hostname;
    } catch {
      return url;
    }
  })();

  const ingestionMessage = useIngestionMessage(domain, isIngesting);

  // ── Edit form ─────────────────────────────────────────────────────────────
  const [name, setName] = useState(client.name);
  const initialUrlRef = useRef(client.website_url ?? "");
  const [editError, setEditError] = useState<string | null>(null);
  const [editSaving, setEditSaving] = useState(false);

  // ── Re-analyze modal ──────────────────────────────────────────────────────
  const [showReAnalyzeModal, setShowReAnalyzeModal] = useState(false);
  const [reAnalyzing, setReAnalyzing] = useState(false);
  const [reAnalyzeError, setReAnalyzeError] = useState<string | null>(null);
  const saveBtnRef = useRef<HTMLButtonElement>(null);

  // ── Delete dialog ─────────────────────────────────────────────────────────
  // The saved name: the dialog asks for it, and the toast names it.
  const [savedName, setSavedName] = useState(client.name);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // Connected platforms, counted when the dialog opens; null while pending or failed.
  const [connectionCount, setConnectionCount] = useState<number | null>(null);
  const [otherYouTubeMayReconnect, setOtherYouTubeMayReconnect] = useState(false);
  // Each open gets an id; a reply for an earlier open, or after close, is ignored.
  const countRequestRef = useRef(0);
  const deleteBtnRef = useRef<HTMLButtonElement>(null);

  // ── Refresh modal ─────────────────────────────────────────────────────────
  const [showRefreshModal, setShowRefreshModal] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const refreshBtnRef = useRef<HTMLButtonElement>(null);

  // ── File upload panel ref (used by low-confidence banner) ─────────────────
  const fileUploadRef = useRef<FileUploadPanelHandle>(null);

  const [voiceSamples, setVoiceSamples] = useState<VoiceSample[]>(client.voice_samples ?? []);
  const [sampleError, setSampleError] = useState<string | null>(null);
  // Where focus goes once a sample delete settles: a row's delete button, or the heading.
  const samplesListRef = useRef<HTMLDivElement>(null);
  const samplesHeadingRef = useRef<HTMLHeadingElement>(null);
  const sampleFocusRef = useRef<number | "heading" | null>(null);
  const [sampleFocusTick, setSampleFocusTick] = useState(0);
  useEffect(() => {
    const target = sampleFocusRef.current;
    if (target === null) return;
    sampleFocusRef.current = null;
    if (target === "heading") {
      samplesHeadingRef.current?.focus();
      return;
    }
    const buttons = samplesListRef.current?.querySelectorAll<HTMLElement>("[data-sample-delete]");
    (buttons?.[target] ?? samplesHeadingRef.current)?.focus();
  }, [sampleFocusTick]);
  const focusSampleAfter = (target: number | "heading") => {
    sampleFocusRef.current = target;
    setSampleFocusTick((n) => n + 1);
  };
  // router.refresh() re-renders the server page with a fresh client but keeps
  // useState, so re-seed the local list whenever the server copy changes.
  // Otherwise a rescan leaves stale rows whose indexes no longer match the server.
  const [samplesFromServer, setSamplesFromServer] = useState(client.voice_samples);
  if (client.voice_samples !== samplesFromServer) {
    setSamplesFromServer(client.voice_samples);
    setVoiceSamples(client.voice_samples ?? []);
  }
  const handleDeleteSample = async (index: number) => {
    const target = voiceSamples[index];
    if (!target) return;
    const prev = voiceSamples;
    setSampleError(null);
    setVoiceSamples(s => s.filter((_, i) => i !== index));
    try {
      // Sending the text lets the server refuse (409) if the sample at this
      // index changed since the page loaded, instead of deleting another one.
      await clientsApi.deleteSample(client.id, index, target.text);
      queryClient.invalidateQueries({ queryKey: ["client", client.id] });
      // The row is gone: the next row's delete, else the previous one, else the heading (2.4.3).
      const left = prev.length - 1;
      focusSampleAfter(left === 0 ? "heading" : index < left ? index : index - 1);
    } catch {
      setVoiceSamples(prev);
      // The row is back: focus returns to its delete button.
      focusSampleAfter(index);
      setSampleError("This sample could not be deleted. The list was refreshed, please try again.");
      router.refresh();
    }
  };

  const handleSave = async () => {
    setEditError(null);
    const urlChanged = websiteUrl.trim() !== initialUrlRef.current;

    if (urlChanged) {
      setReAnalyzeError(null);
      setShowReAnalyzeModal(true);
      return;
    }

    setEditSaving(true);
    try {
      const result = await clientsApi.patch(client.id, { name: name.trim() });
      if ("requires_confirmation" in result) return;
      setName(result.name);
      setSavedName(result.name);
      useClientStore.getState().updateClientName(client.id, result.name);
    } catch (err: unknown) {
      setEditError(err instanceof Error ? err.message : "Failed to save changes.");
    } finally {
      setEditSaving(false);
    }
  };

  const handleConfirmReAnalyze = async () => {
    setReAnalyzing(true);
    setReAnalyzeError(null);
    try {
      const result = await clientsApi.patch(client.id, {
        name: name.trim(),
        website_url: websiteUrl.trim(),
        confirm_url_change: true,
      });
      if ("requires_confirmation" in result) return;
      setName(result.name);
      setSavedName(result.name);
      useClientStore.getState().updateClientName(client.id, result.name);
      initialUrlRef.current = websiteUrl.trim();
      setHasVoiceProfile(false);
      setShowReAnalyzeModal(false);
      if (result.job_id) {
        setJobId(String(result.job_id));
      }
    } catch (err: unknown) {
      // Shown inside the open dialog, next to the action that failed.
      setReAnalyzeError(
        err instanceof Error && err.message ? err.message : "Could not change the website. Try again."
      );
    } finally {
      setReAnalyzing(false);
    }
  };

  const openDeleteDialog = () => {
    setDeleteError(null);
    setConnectionCount(null);
    setOtherYouTubeMayReconnect(false);
    setShowDeleteModal(true);
    const requestId = ++countRequestRef.current;
    publishingApi
      .listConnections(client.id)
      .then(({ items }) => {
        if (requestId !== countRequestRef.current) return;
        setConnectionCount(items.filter((item) => item.connected).length);
        setOtherYouTubeMayReconnect(items.some(endsAccessBesideOtherClient));
      })
      .catch(() => {
        // The count stays unknown; the dialog names the connections without a number.
      });
  };

  const closeDeleteDialog = () => {
    // Drops the pending count: its reply belongs to a closed dialog.
    countRequestRef.current += 1;
    setShowDeleteModal(false);
    setDeleteError(null);
  };

  const handleDelete = async () => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await clientsApi.delete(client.id);
    } catch (err: unknown) {
      // Shown inside the open dialog, next to the action that failed.
      setDeleteError(
        err instanceof Error && err.message ? err.message : `${savedName} could not be deleted. Try again.`
      );
      setDeleting(false);
      return;
    }
    const store = useClientStore.getState();
    const wasActive = store.activeClientId === client.id;
    store.removeClient(client.id);
    // removeClient makes the next Client active when this one was.
    const after = useClientStore.getState();
    const next = after.clients.find((c) => c.id === after.activeClientId) ?? null;
    useUIStore.getState().addToast(deletedClientToast(savedName, wasActive, next?.name ?? null), "success");
    queryClient.invalidateQueries({ queryKey: ["clients"] });
    closeDeleteDialog();
    setDeleting(false);
    router.push("/clients");
  };

  const handleRefreshConfirm = async () => {
    setRefreshing(true);
    setRefreshError(null);
    try {
      const { job_id } = await clientsApi.ingest(client.id);
      // The current brand voice stays until the new one is ready, so it is
      // not cleared here: a failed update keeps it.
      setJobId(String(job_id));
      setShowRefreshModal(false);
    } catch (err: unknown) {
      setRefreshError(err instanceof Error && err.message ? err.message : UPDATE_BRAND_VOICE_ERROR);
    } finally {
      setRefreshing(false);
    }
  };

  const reAnalyzeDomain = (() => {
    const url = websiteUrl.trim();
    if (!url) return "";
    try {
      return new URL(url).hostname;
    } catch {
      return url;
    }
  })();

  const profileContent = (
    <>
      {/* ── Edit client ─────────────────────────────────────────────────── */}
      <section aria-labelledby="edit-heading" className="mb-10">
        <h2 id="edit-heading" className="font-display text-2xl font-bold text-ink mb-4">
          Edit client
        </h2>

        <div className="space-y-4 max-w-md">
          <div>
            <label htmlFor="client-name" className="block text-xs font-medium text-ink mb-1">
              Client name
            </label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              id="client-name"
            />
          </div>
          <div>
            <label htmlFor="client-website-url" className="block text-xs font-medium text-ink mb-1">
              Website URL
            </label>
            <Input
              value={websiteUrl}
              onChange={(e) => setWebsiteUrl(e.target.value)}
              type="url"
              id="client-website-url"
              placeholder="https://example.com"
            />
          </div>

          {editError && (
            <p role="alert" className="text-sm text-danger">
              {editError}
            </p>
          )}

          <Button
            ref={saveBtnRef}
            onClick={handleSave}
            disabled={editSaving}
            aria-busy={editSaving}
          >
            {editSaving ? "Saving..." : "Save changes"}
          </Button>
        </div>
      </section>

      <hr className="border-border mb-10" />

      {/* ── Danger zone ─────────────────────────────────────────────────── */}
      <section aria-labelledby="danger-heading" className="max-w-md border border-danger p-6">
        <h2 id="danger-heading" className="font-display text-2xl font-bold text-ink mb-2">
          Danger zone
        </h2>
        <p className="text-sm text-graphite mb-4">
          Deleting a Client removes its Campaigns, brand voice, connections and files.
        </p>
        <Button ref={deleteBtnRef} variant="danger" onClick={openDeleteDialog}>
          Delete client
        </Button>
      </section>
    </>
  );

  const voiceContent = (
    <>
      {client.brand_voice_profile?.low_confidence === true && (
        <div className="mb-6">
          <LowConfidenceBanner onAddContent={() => fileUploadRef.current?.triggerFileInput()} />
        </div>
      )}

      {/* ── Brand voice ────────────────────────────────────────────────── */}
      <section aria-labelledby="bvp-heading" className="mb-10">
        <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1">
          <h2 id="bvp-heading" className="font-display text-2xl font-bold text-ink">
            Brand voice
          </h2>
          <VoiceStatus state={isIngesting ? "building" : hasVoiceProfile ? "ready" : "missing"} />
        </div>

        {isIngesting ? (
          <p role="status" className="flex items-center gap-2 font-mono text-sm text-graphite">
            <Loader2 className="size-4 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
            {ingestionMessage || `Scraping ${domain}...`}
          </p>
        ) : jobFailed ? (
          <div>
            <p className="text-sm text-graphite mb-4">
              {hasVoiceProfile
                ? `The refresh could not be completed. Your previous profile has been kept. You can also complete the voice questionnaire to replace it.`
                : `Couldn't extract content from ${domain || "the website"}. Complete the voice questionnaire to set up your profile.`}
            </p>
            <Link
              href={`/clients/${client.id}/voice?mode=questionnaire`}
              className={`${secondaryBtn} inline-flex min-h-11 items-center`}
            >
              Complete questionnaire
            </Link>
          </div>
        ) : !hasVoiceProfile ? (
          <div>
            <p className="text-graphite mb-4">
              No brand voice yet. Upload content or complete the voice questionnaire.
            </p>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={() => fileUploadRef.current?.triggerFileInput()}
                className={`${secondaryBtn} inline-flex min-h-11 items-center`}
              >
                Upload content
              </button>
              <Link
                href={`/clients/${client.id}/voice?mode=questionnaire`}
                className={`${secondaryBtn} inline-flex min-h-11 items-center`}
              >
                Complete questionnaire
              </Link>
            </div>
          </div>
        ) : (
          <BrandVoicePreview clientId={client.id} clientName={savedName} profile={voiceProfile}>
            <Button
              ref={refreshBtnRef}
              type="button"
              variant="quiet"
              size="sm"
              iconStart={RefreshCw}
              onClick={() => setShowRefreshModal(true)}
            >
              Update brand voice
            </Button>
          </BrandVoicePreview>
        )}
      </section>

      <hr className="border-border mb-10" />

      {/* ── Content files ───────────────────────────────────────────────── */}
      <section className="mb-10">
        <FileUploadPanel ref={fileUploadRef} clientId={client.id} />
      </section>

      <hr className="border-border mb-10" />

      {/* ── Writing samples ─────────────────────────────────────────────── */}
      <section aria-labelledby="samples-heading" className="mb-10">
        <h2
          id="samples-heading"
          ref={samplesHeadingRef}
          tabIndex={-1}
          className="font-display text-2xl font-bold text-ink mb-4"
        >
          Writing samples
        </h2>
        {sampleError && (
          <p role="alert" className="text-sm text-danger mb-3">
            {sampleError}
          </p>
        )}
        {voiceSamples.length === 0 ? (
          <p className="text-sm text-graphite">
            No writing samples stored yet. Update brand voice from your website or add questionnaire samples to collect some.
          </p>
        ) : (
          <div ref={samplesListRef} className="border border-border divide-y divide-border">
            {voiceSamples.map((sample, i) => (
              <SampleRow key={`${sample.source}-${i}-${sample.added_at}`} sample={sample} onDelete={() => handleDeleteSample(i)} />
            ))}
          </div>
        )}
      </section>
    </>
  );

  const connectionsContent = (
    <PlatformConnectionsClient clientId={client.id} embedded />
  );

  return (
    <>
      <ClientDetailTabs
        profileContent={profileContent}
        voiceContent={voiceContent}
        connectionsContent={connectionsContent}
      />

      {/* ── Website change confirmation: the backend removes the voice now ── */}
      <ConfirmDialog
        isOpen={showReAnalyzeModal}
        onClose={() => { setShowReAnalyzeModal(false); setReAnalyzeError(null); }}
        onConfirm={handleConfirmReAnalyze}
        error={reAnalyzeError}
        title="Change the website and rebuild the brand voice?"
        consequences={[
          "The current brand voice is removed now.",
          reAnalyzeDomain
            ? `A new brand voice is built from ${reAnalyzeDomain}.`
            : "A new brand voice is built from the new website.",
        ]}
        irreversible
        tone="danger"
        confirmLabel="Save and update brand voice"
        isLoading={reAnalyzing}
        triggerRef={saveBtnRef}
      />

      {/* ── Delete confirmation: what goes with it, then type the name ── */}
      <ConfirmDialog
        isOpen={showDeleteModal}
        onClose={closeDeleteDialog}
        onConfirm={handleDelete}
        title={`Delete ${savedName}?`}
        description="These are deleted with it:"
        consequences={deleteClientConsequences({
          campaigns: client.campaign_count,
          hasBrandVoice: hasVoiceProfile,
          samples: voiceSamples.length,
          // Pending or failed: the line reads "Its connections and their tokens".
          connections: connectionCount,
          otherYouTubeMayReconnect,
        })}
        irreversible
        tone="danger"
        typeToConfirm={savedName}
        confirmLabel={`Delete ${savedName}`}
        loadingLabel="Deleting"
        isLoading={deleting}
        error={deleteError}
        triggerRef={deleteBtnRef}
      />

      {/* ── Update brand voice confirmation (shared with the voice page) ── */}
      <UpdateBrandVoiceDialog
        isOpen={showRefreshModal}
        onClose={() => { setShowRefreshModal(false); setRefreshError(null); }}
        onConfirm={handleRefreshConfirm}
        clientName={client.name}
        isLoading={refreshing}
        triggerRef={refreshBtnRef}
        error={refreshError}
      />
    </>
  );
}
