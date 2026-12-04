"use client";

import { ChoiceGroup } from "@/components/ui/ChoiceGroup";

export type ArticleTemplate = "standard" | "how-to" | "listicle" | "thought-leadership";

interface TemplateOption {
  value: ArticleTemplate;
  label: string;
  tagline: string;
  outline: string[];
}

const TEMPLATES: TemplateOption[] = [
  {
    value: "standard",
    label: "Standard",
    tagline: "Hook, body sections, FAQ, conclusion",
    outline: ["TL;DR", "BLUF intro", "3 or 4 H2 body sections", "FAQ", "Conclusion"],
  },
  {
    value: "how-to",
    label: "How-to guide",
    tagline: "Step-by-step instructional",
    outline: ["TL;DR", "What you will need", "Steps 1 to 5", "Common mistakes", "FAQ", "Wrap-up"],
  },
  {
    value: "listicle",
    label: "Listicle",
    tagline: "Numbered top N format",
    outline: ["Hook paragraph", "Numbered items (each ~100 words)", "Recap"],
  },
  {
    value: "thought-leadership",
    label: "Thought leadership",
    tagline: "Opinion-driven personal take",
    outline: ["Bold opener", "Your argument", "Your evidence", "Counter-argument", "Rebuttal", "Call to action"],
  },
];

interface TemplateSelectorProps {
  value: ArticleTemplate;
  onChange: (v: ArticleTemplate) => void;
}

export function TemplateSelector({ value, onChange }: TemplateSelectorProps) {
  return (
    <ChoiceGroup
      className="mb-6"
      label="Article structure"
      layout="cards"
      columns={2}
      options={TEMPLATES.map((tpl) => ({
        value: tpl.value,
        label: tpl.label,
        hint: tpl.tagline,
        tooltip: `Structure: ${tpl.outline.join(", ")}.`,
      }))}
      value={value}
      onChange={onChange}
    />
  );
}
