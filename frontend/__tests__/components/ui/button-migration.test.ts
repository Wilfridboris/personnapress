import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Files whose hand-copied hard-shadow primaries moved to the shared Button (s02).
// The Dashboard and Campaigns pages lost their header action in s12 (Create
// replaces it), so they have no button left to check.
const MIGRATED = [
  "components/campaigns/CampaignList.tsx",
  "components/clients/CreateClientForm.tsx",
  "components/roadmap/RoadmapListClient.tsx",
  "app/(auth)/reset-password/ResetPasswordClient.tsx",
];

const root = resolve(__dirname, "../../..");

// EmptyState (s08) draws its actions with the shared Button, so a file whose
// only button moved into an EmptyState still uses the kit. Each name must come
// from its own module (or the kit index), never a mismatched pair.
const IMPORTS_BUTTON = /import\s*\{[^}]*\bButton\b[^}]*\}\s*from\s*"@\/components\/ui(\/Button)?"/;
const IMPORTS_EMPTY_STATE = /import\s*\{[^}]*\bEmptyState\b[^}]*\}\s*from\s*"@\/components\/ui(\/EmptyState)?"/;
const usesKitButton = (source: string) => IMPORTS_BUTTON.test(source) || IMPORTS_EMPTY_STATE.test(source);

describe("Button migration guard", () => {
  it("matches only exact name and module pairs", () => {
    expect(usesKitButton('import { Button } from "@/components/ui/Button";')).toBe(true);
    expect(usesKitButton('import { Button } from "@/components/ui";')).toBe(true);
    expect(usesKitButton('import { EmptyState } from "@/components/ui/EmptyState";')).toBe(true);
    expect(usesKitButton('import { EmptyState } from "@/components/ui";')).toBe(true);
    expect(usesKitButton('import { Button } from "@/components/ui/EmptyState";')).toBe(false);
    expect(usesKitButton('import { EmptyState } from "@/components/ui/Button";')).toBe(false);
    expect(usesKitButton('import { RevoiceButton } from "@/components/campaigns/RevoiceButton";')).toBe(false);
  });

  for (const file of MIGRATED) {
    describe(file, () => {
      const source = readFileSync(resolve(root, file), "utf8");

      it("has no hand-copied hard shadow", () => {
        expect(source).not.toContain("shadow-[4px");
        expect(source).not.toContain("shadow-brutal");
      });

      // EmptyState (s08) draws its actions with the shared Button, so a file
      // whose only button moved into an EmptyState still uses the kit.
      it("imports the shared Button", () => {
        const button = /import\s*\{[^}]*\bButton\b[^}]*\}\s*from\s*"@\/components\/ui(\/Button)?"/;
        const emptyState = /import\s*\{[^}]*\bEmptyState\b[^}]*\}\s*from\s*"@\/components\/ui(\/EmptyState)?"/;
        expect(button.test(source) || emptyState.test(source)).toBe(true);
      });
    });
  }
});
