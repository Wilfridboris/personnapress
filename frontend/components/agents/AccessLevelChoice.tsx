"use client";

import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { InlineAlert } from "@/components/ui/InlineAlert";
import {
  ACCESS_INSTRUCTIONS,
  ACCESS_QUESTION,
  DRAFT_HINT,
  DRAFT_LABEL,
  FULL_HINT,
  FULL_LABEL,
  FULL_WARNING,
  FULL_WARNING_TITLE,
} from "@/lib/aiAgents";
import type { AgentTokenScope } from "@/lib/types";

interface AccessLevelChoiceProps {
  value: AgentTokenScope;
  onChange: (value: AgentTokenScope) => void;
  disabled?: boolean;
  className?: string;
}

/** What an agent may do, with the risk of Full access said where it is chosen. */
export function AccessLevelChoice({ value, onChange, disabled, className }: AccessLevelChoiceProps) {
  return (
    <div className={className}>
      <ChoiceGroup
        layout="cards"
        label={ACCESS_QUESTION}
        instructions={ACCESS_INSTRUCTIONS}
        options={[
          { value: "draft", label: DRAFT_LABEL, hint: DRAFT_HINT },
          { value: "full", label: FULL_LABEL, hint: FULL_HINT },
        ]}
        value={value}
        onChange={onChange}
        disabled={disabled}
      />
      {value === "full" && (
        <InlineAlert tone="act" live title={FULL_WARNING_TITLE} className="mt-2">
          {FULL_WARNING}
        </InlineAlert>
      )}
    </div>
  );
}
