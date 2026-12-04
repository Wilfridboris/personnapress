import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Every app page draws its H1 through components/ui/PageHeader.tsx (Kit 4.5).
// Scanned: the signed-in app (app/(app)) and shared components. Public
// marketing and auth pages are outside the UX rollout (SPEC non-goals), so
// app/(public), app/(auth) and components/marketing are not scanned.
const root = resolve(__dirname, "../../..");
const SCANNED_DIRS = ["app/(app)", "components"];
const SKIPPED_DIRS = ["components/marketing"];
const H1_ALLOWED = new Set([
  "components/ui/PageHeader.tsx",
  // Campaign page header (s17).
  "app/(app)/campaigns/[id]/ApprovalGateClient.tsx",
  // Onboarding (s35).
  "components/onboarding/OnboardingFlow.tsx",
]);

// Built from parts so this file never matches itself.
const H1_TAG = new RegExp(["<", "h1", String.raw`[\s>]`].join(""));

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

const files = SCANNED_DIRS.flatMap((dir) => sourceFiles(resolve(root, dir)))
  .map((full) => ({
    path: relative(root, full).split("\\").join("/"),
    source: readFileSync(full, "utf8"),
  }))
  .filter((f) => !SKIPPED_DIRS.some((dir) => f.path.startsWith(`${dir}/`)));

const BACK_LABELS: [string, string][] = [
  ["app/(app)/campaigns/new/page.tsx", "Back to Content"],
  ["app/(app)/campaigns/[id]/page.tsx", "Back to Content"],
  ["app/(app)/blog/[id]/article-editor.tsx", "Back to Blog"],
  ["components/clipping/library/RecordingPage.tsx", "Back to Clips"],
  ["components/roadmap/PlanMyWeekClient.tsx", "Back to Plan My Week"],
  ["components/roadmap/RoadmapReviewClient.tsx", "Back to Plan My Week"],
  ["components/clients/VoiceSetupPage.tsx", "Back to Client"],
];

const RETIRED_BACK_LABELS = ["Back to campaigns", "Back to Campaigns", "My Blog", "All recordings", "Back to plans", "Back to client"];

describe("PageHeader migration guard (Kit 4.5)", () => {
  it("scans the source tree", () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.some((f) => f.path === "components/ui/PageHeader.tsx")).toBe(true);
  });

  it("recognises an h1 tag", () => {
    const tag = ["<", "h1"].join("");
    expect(H1_TAG.test(`${tag}>Title`)).toBe(true);
    expect(H1_TAG.test(`${tag} className="x">`)).toBe(true);
    expect(H1_TAG.test(`${tag}0`)).toBe(false);
  });

  it("draws h1 only in PageHeader and the listed screens not yet moved", () => {
    const offenders = files
      .filter((f) => H1_TAG.test(f.source))
      .map((f) => f.path)
      .filter((path) => !H1_ALLOWED.has(path));
    expect(offenders).toEqual([]);
  });

  it("keeps the allow list honest: every listed file still draws an h1", () => {
    const stale = [...H1_ALLOWED].filter((path) => {
      const file = files.find((f) => f.path === path);
      return !file || !H1_TAG.test(file.source);
    });
    expect(stale).toEqual([]);
  });

  it("uses the agreed back link labels", () => {
    for (const [path, label] of BACK_LABELS) {
      const source = readFileSync(resolve(root, path), "utf8");
      expect(source, path).toContain(label);
      for (const retired of RETIRED_BACK_LABELS) {
        expect(source.includes(`"${retired}"`) || source.includes(`>${retired}<`) || new RegExp(`^\\s*${retired}\\s*$`, "m").test(source), `${path}: ${retired}`).toBe(false);
      }
    }
  });
});
