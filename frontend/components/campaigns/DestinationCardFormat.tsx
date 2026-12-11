"use client";

import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { FORMAT_LABELS, formatHint } from "@/lib/formatHint";
import type { FormatLimits, PostFormat } from "@/lib/types";

export interface DestinationCardFormatProps {
  /** Spoken platform name, e.g. "Facebook". */
  platformName: string;
  value: PostFormat;
  /** The formats the platform can publish today, in the backend's order. */
  formats: PostFormat[];
  formatLimits?: FormatLimits[];
  /** Why the format cannot change now (kit 6.3 lock); undefined when it can. */
  lockReason?: string;
  /** True while a format change is saving. */
  saving?: boolean;
  /** Read-only card: the format shows as text, with its hint. */
  readOnly?: boolean;
  onSelect: (format: PostFormat) => void;
}

/**
 * Kit 6.3 format row: a segmented choice of the formats the platform can
 * publish, and under it a one-line hint built from the backend limits. A
 * locked format keeps the group visible but disabled, with the reason as text.
 */
export function DestinationCardFormat({
  platformName,
  value,
  formats,
  formatLimits,
  lockReason,
  saving = false,
  readOnly = false,
  onSelect,
}: DestinationCardFormatProps) {
  const hint = formatHint(value, formatLimits);

  if (readOnly || formats.length <= 1) {
    return (
      <div className="space-y-1">
        <p className="text-sm text-ink">
          <span className="text-graphite">Format: </span>
          {FORMAT_LABELS[value] ?? value}
        </p>
        {hint ? <p className="text-sm text-graphite">{hint}</p> : null}
      </div>
    );
  }

  const options: ChoiceOption<PostFormat>[] = formats.map((format) => ({
    value: format,
    label: FORMAT_LABELS[format] ?? format,
  }));
  const disabledReason = lockReason ?? (saving ? "Saving the format." : undefined);

  return (
    <div className="space-y-2">
      <ChoiceGroup
        label="Format"
        labelSuffix={`for ${platformName}`}
        layout="segmented"
        options={options}
        value={formats.includes(value) ? value : null}
        onChange={onSelect}
        disabled={!!disabledReason}
        disabledReason={disabledReason}
        instructions="Use the arrow keys to move between formats, then press Enter or Space to choose."
      />
      {hint ? <p className="text-sm text-graphite">{hint}</p> : null}
    </div>
  );
}
