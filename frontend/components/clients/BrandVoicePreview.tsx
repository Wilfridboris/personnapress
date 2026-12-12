"use client";

import { useState, type ReactNode } from "react";
import { PenLine, Shuffle } from "lucide-react";
import { clientsApi } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import type { ExpandedBrandVoiceProfile } from "@/lib/types";

export const VOICE_EXAMPLE_ERROR = "PersonnaPress could not write another example. Try again in a moment.";

/**
 * The stored sentence that shows how a Client sounds: the first voice anchor
 * sentence, else the first signature phrase. Null when the profile has neither.
 */
export function storedVoiceSentence(profile: ExpandedBrandVoiceProfile | null | undefined): string | null {
  const first = (list: string[] | undefined) => list?.find((s) => typeof s === "string" && s.trim())?.trim();
  return first(profile?.voice_anchor_sentences) ?? first(profile?.signature_phrases) ?? null;
}

interface BrandVoicePreviewProps {
  clientId: string;
  clientName: string;
  profile: ExpandedBrandVoiceProfile | null | undefined;
  /** Extra actions after Edit and Show another example, such as Update brand voice. */
  children?: ReactNode;
}

/**
 * A ready brand voice, shown as a sentence in the Client's voice. The stored
 * sentence comes first (free); "Show another example" asks the AI preview,
 * which costs a call and is rate limited, so it runs only when asked. A failed
 * example keeps the sentence on screen and says so in plain words.
 */
export function BrandVoicePreview({ clientId, clientName, profile, children }: BrandVoicePreviewProps) {
  const stored = storedVoiceSentence(profile);
  const [example, setExample] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A new profile (a rebuilt brand voice) drops the old AI example and its error.
  const [seenProfile, setSeenProfile] = useState(profile);
  if (seenProfile !== profile) {
    setSeenProfile(profile);
    setExample(null);
    setError(null);
  }
  const sentence = example ?? stored;

  async function showAnother() {
    setLoading(true);
    setError(null);
    try {
      const { preview } = await clientsApi.voicePreview(clientId);
      const text = typeof preview === "string" ? preview.trim() : "";
      if (text) setExample(text);
      else setError(VOICE_EXAMPLE_ERROR);
    } catch {
      setError(VOICE_EXAMPLE_ERROR);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="border border-border bg-white p-6">
      <p className="text-sm text-graphite">{`An example in ${clientName}'s voice`}</p>
      {/* Polite: a new example is read out when it replaces the last one. */}
      <div aria-live="polite" className="mt-3">
        {sentence ? (
          <blockquote className="border-l-2 border-ink pl-4 text-[1.0625rem] leading-relaxed text-ink whitespace-pre-line break-words text-pretty">
            {sentence}
          </blockquote>
        ) : (
          <p className="text-sm text-graphite">
            No example sentence is stored yet. Show another example to read one.
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
      <div className="mt-5 flex flex-wrap items-center gap-3">
        <Button href={`/clients/${encodeURIComponent(clientId)}/voice`} variant="secondary" size="sm" iconStart={PenLine}>
          Edit
        </Button>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          iconStart={Shuffle}
          onClick={showAnother}
          loading={loading}
          loadingLabel="Writing an example"
        >
          Show another example
        </Button>
        {children}
      </div>
    </div>
  );
}
