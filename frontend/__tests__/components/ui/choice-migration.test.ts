import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Every radio group goes through components/ui/ChoiceGroup.tsx (Kit 4.10).
// The files below still draw their own radios; each moves onto ChoiceGroup in
// the story that owns that screen. Remove a file from this list when it moves.
const root = resolve(__dirname, "../../..");
const SCANNED_DIRS = ["app", "components"];
const RADIO_ALLOWED = new Set([
  "components/ui/ChoiceGroup.tsx",
  // Campaign page GitHub Pages publish mode (Campaign page stories).
  "app/(app)/campaigns/[id]/approval-panel.tsx",
  // Destination card media and Story pickers (s20, s21).
  "components/campaigns/LegVideoPicker.tsx",
  "components/campaigns/StoryMediaChooser.tsx",
  // Clip studio controls (s41, s42).
  "components/clipping/captions/CaptionControl.tsx",
  "components/clipping/export/ClipExportPanel.tsx",
  "components/clipping/reframe/ReframeControl.tsx",
  // Blog API token scope (connections stories).
  "components/publishing/DeliveryTokensCard.tsx",
]);

// Files batch 1 (s05, s06, s11, s10) touched: no Tailwind red classes left.
const BATCH_1_FILES = [
  "app/(app)/campaigns/[id]/approval-panel.tsx",
  "app/(app)/campaigns/new/page.tsx",
  "components/campaigns/FormatSelector.tsx",
  "components/campaigns/GenerationModeSelector.tsx",
  "components/campaigns/LengthSelector.tsx",
  "components/campaigns/TemplateSelector.tsx",
  "components/clipping/export/ClipCampaignAction.tsx",
  "components/layout/TrialNudgeToast.tsx",
  "components/publishing/PlatformConnectionCard.tsx",
  "components/publishing/PlatformConnectionsClient.tsx",
  "components/roadmap/PlanMyWeekClient.tsx",
  "components/roadmap/PostEditPanel.tsx",
  "components/roadmap/RoadmapReviewClient.tsx",
  "components/roadmap/StickyApproveFooter.tsx",
  "components/ui/ChoiceGroup.tsx",
  "components/ui/Disclosure.tsx",
  "components/ui/Field.tsx",
  "components/ui/FieldError.tsx",
  "components/ui/InlineAlert.tsx",
  "components/ui/NumberStepper.tsx",
  "components/ui/Toast.tsx",
  "components/ui/Tooltip.tsx",
  "hooks/useStickyFooter.ts",
  "lib/stores/useUIStore.ts",
];

// Searched strings are built from parts so this file never matches itself.
const QUOTE = String.raw`["'\x60]`;
// type="radio" and role="radio" in JSX, with or without braces, any quote.
const NATIVE_RADIO = new RegExp(["type", String.raw`\s*=\s*\{?\s*`, QUOTE, "radio", QUOTE].join(""));
const ROLE_RADIO = new RegExp(["role", String.raw`\s*=\s*\{?\s*`, QUOTE, "radio", QUOTE].join(""));
// role={...} expressions that can resolve to the radio role, e.g. role={multiple ? "checkbox" : "radio"}.
const ROLE_RADIO_EXPRESSION = new RegExp(
  ["role", String.raw`\s*=\s*\{[^}]*`, QUOTE, "radio", QUOTE, String.raw`[^}]*\}`].join("")
);
// Any Tailwind colour utility in the red family, with or without a variant prefix.
const RED_CLASS = new RegExp(
  String.raw`\b(text|bg|border|ring|outline|fill|stroke|divide|decoration|from|via|to)(-[xytrblse])?-${"red"}-`
);

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      out.push(...sourceFiles(full));
    } else if (/\.(ts|tsx)$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

const files = SCANNED_DIRS.flatMap((dir) => sourceFiles(resolve(root, dir))).map((full) => ({
  path: relative(root, full).split("\\").join("/"),
  source: readFileSync(full, "utf8"),
}));

function draws(source: string): boolean {
  return NATIVE_RADIO.test(source) || ROLE_RADIO.test(source) || ROLE_RADIO_EXPRESSION.test(source);
}

describe("ChoiceGroup migration guard (Kit 4.10)", () => {
  it("scans the source tree", () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.some((f) => f.path === "components/ui/ChoiceGroup.tsx")).toBe(true);
  });

  it("recognises every way of writing a radio", () => {
    const radio = ["ra", "dio"].join("");
    for (const sample of [
      `type="${radio}"`,
      `type='${radio}'`,
      `role={"${radio}"}`,
      `role = '${radio}'`,
      `role={multiple ? "checkbox" : "${radio}"}`,
      `role={isGroup ? '${radio}' : undefined}`,
    ]) {
      expect(draws(sample)).toBe(true);
    }
    expect(draws(`role="${radio}group"`)).toBe(false);
    expect(draws(`role={multiple ? "group" : "${radio}group"}`)).toBe(false);
    const red = "red";
    for (const utility of ["text", "bg", "border", "border-l", "ring", "outline", "fill", "stroke"]) {
      expect(RED_CLASS.test(`className="hover:${utility}-${red}-600"`)).toBe(true);
    }
    expect(RED_CLASS.test(`className="text-danger border-danger"`)).toBe(false);
  });

  it("draws radios only in ChoiceGroup and the listed screens not yet moved", () => {
    const offenders = files
      .filter((f) => draws(f.source))
      .map((f) => f.path)
      .filter((path) => !RADIO_ALLOWED.has(path));
    expect(offenders).toEqual([]);
  });

  it("keeps the allow list honest: every listed file still draws a radio", () => {
    const stale = [...RADIO_ALLOWED].filter((path) => {
      const file = files.find((f) => f.path === path);
      return !file || !draws(file.source);
    });
    expect(stale).toEqual([]);
  });

  it("still finds ChoiceGroup's own radio role", () => {
    const choiceGroup = files.find((f) => f.path === "components/ui/ChoiceGroup.tsx");
    expect(choiceGroup && draws(choiceGroup.source)).toBe(true);
  });

  it("leaves no red Tailwind classes in the files batch 1 touched", () => {
    const all = new Map(
      [...BATCH_1_FILES].map((path) => [path, readFileSync(resolve(root, path), "utf8")] as const)
    );
    const offenders = [...all].filter(([, source]) => RED_CLASS.test(source)).map(([path]) => path);
    expect(offenders).toEqual([]);
  });
});
