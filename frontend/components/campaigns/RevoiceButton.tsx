"use client";

import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";

const REVOICE_ERROR = "Could not create the re-voiced Campaign. Try again.";

interface RevoiceButtonProps {
  campaignId: string;
  campaignTitle: string;
}

export function RevoiceButton({ campaignId, campaignTitle }: RevoiceButtonProps) {
  const router = useRouter();
  const [showModal, setShowModal] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleConfirm = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/api/v1/campaigns/${campaignId}/revoice`,
        { method: "POST", credentials: "include" },
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.error?.message ?? REVOICE_ERROR);
      }
      const { new_campaign_id, job_id } = await res.json();
      setLoading(false);
      setShowModal(false);
      router.push(`/campaigns/${new_campaign_id}?job_id=${job_id}`);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : REVOICE_ERROR);
      setLoading(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={() => { setError(null); setShowModal(true); }}
        aria-label={`Re-voice: ${campaignTitle}`}
        className="inline-flex items-center gap-1.5 px-3 py-2 min-h-[44px] border border-border bg-transparent text-sm text-graphite transition-colors duration-150 hover:border-ink hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1"
      >
        <RefreshCw className="size-3.5" aria-hidden="true" />
        Re-voice
      </button>
      <ConfirmDialog
        isOpen={showModal}
        onClose={() => { if (!loading) setShowModal(false); }}
        onConfirm={handleConfirm}
        title="Re-voice this Campaign?"
        description={campaignTitle}
        consequences={[
          "A new Campaign is written with the current brand voice.",
          "The original Campaign does not change.",
          "The new Campaign needs review before it publishes.",
        ]}
        confirmLabel="Create re-voiced Campaign"
        loadingLabel="Creating"
        isLoading={loading}
        error={error}
      />
    </>
  );
}
