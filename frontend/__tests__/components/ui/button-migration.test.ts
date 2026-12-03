import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Files whose hand-copied hard-shadow primaries moved to the shared Button (s02).
const MIGRATED = [
  "app/(app)/dashboard/page.tsx",
  "app/(app)/campaigns/page.tsx",
  "components/campaigns/CampaignList.tsx",
  "components/clients/CreateClientForm.tsx",
  "components/roadmap/RoadmapListClient.tsx",
  "app/(auth)/reset-password/ResetPasswordClient.tsx",
];

const root = resolve(__dirname, "../../..");

describe("Button migration guard", () => {
  for (const file of MIGRATED) {
    describe(file, () => {
      const source = readFileSync(resolve(root, file), "utf8");

      it("has no hand-copied hard shadow", () => {
        expect(source).not.toContain("shadow-[4px");
        expect(source).not.toContain("shadow-brutal");
      });

      it("imports the shared Button", () => {
        expect(source).toMatch(/import\s*\{[^}]*\bButton\b[^}]*\}\s*from\s*"@\/components\/ui(\/Button)?"/);
      });
    });
  }
});
