"use client";

import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import type { CampaignGenerationMode } from "@/lib/types";

type ContentType = "blog_full" | "social_only";

interface ModeOption {
  value: CampaignGenerationMode;
  label: string;
  taglines: Record<ContentType, string>;
}

const MODES: ModeOption[] = [
  {
    value: "generate",
    label: "Generate from my notes",
    taglines: {
      blog_full: "Turn rough notes into a full article and social posts",
      social_only: "Turn rough notes into a post for each platform",
    },
  },
  {
    value: "assist",
    label: "Assist my writing",
    taglines: {
      blog_full: "Keep my writing and only fix grammar and logic",
      social_only: "Keep my wording, just polish and fit each platform",
    },
  },
];

interface GenerationModeSelectorProps {
  value: CampaignGenerationMode;
  onChange: (v: CampaignGenerationMode) => void;
  contentType?: ContentType;
}

export function GenerationModeSelector({ value, onChange, contentType = "blog_full" }: GenerationModeSelectorProps) {
  return (
    <ChoiceGroup
      className="mb-6"
      label="Generation mode"
      layout="cards"
      options={MODES.map((mode) => ({ value: mode.value, label: mode.label, hint: mode.taglines[contentType] }))}
      value={value}
      onChange={onChange}
    />
  );
}
