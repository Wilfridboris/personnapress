"use client";

import { ChoiceGroup } from "@/components/ui/ChoiceGroup";

export type TargetLength = "300-500" | "600-1000" | "1500-2500";

interface LengthOption {
  value: TargetLength;
  label: string;
  range: string;
  description: string;
}

const OPTIONS: LengthOption[] = [
  {
    value: "300-500",
    label: "Quick read",
    range: "300 to 500 words",
    description: "Short update or news",
  },
  {
    value: "600-1000",
    label: "Standard",
    range: "600 to 1,000 words",
    description: "Guide or blog article",
  },
  {
    value: "1500-2500",
    label: "In depth",
    range: "1,500 to 2,500 words",
    description: "Comprehensive or competitive",
  },
];

interface LengthSelectorProps {
  value: TargetLength;
  onChange: (v: TargetLength) => void;
}

export function LengthSelector({ value, onChange }: LengthSelectorProps) {
  return (
    <div className="mb-6">
      <ChoiceGroup
        label="Target length"
        layout="cards"
        columns={3}
        options={OPTIONS.map((opt) => ({
          value: opt.value,
          label: opt.label,
          hint: `${opt.range}. ${opt.description}.`,
        }))}
        value={value}
        onChange={onChange}
      />
      {value === "300-500" && (
        <p
          role="status"
          aria-live="polite"
          className="mt-2 font-body text-xs text-graphite border-l-2 border-ink/30 pl-3"
        >
          TL;DR and FAQ sections are omitted at this length.
        </p>
      )}
    </div>
  );
}
