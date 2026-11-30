/**
 * Bundle boundaries for the media engine (Story 31.1, CA-1, CA-6):
 * - Mediabunny is imported only by the adapter, and only dynamically.
 * - No route, layout, or unrelated component imports `lib/clipping` statically,
 *   and nothing outside the Clips area imports it at all.
 * - The worker is created with the literal `new Worker(new URL(...))` form the
 *   bundler detects, from the app's own origin (no CDN URL anywhere).
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..", "..", "..");

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === ".next" || name.startsWith(".")) continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (/\.(ts|tsx|mts|js|jsx)$/.test(name)) out.push(full);
  }
  return out;
}

const SOURCE_FILES = ["app", "components", "hooks", "lib"].flatMap((d) => walk(join(ROOT, d)));
const rel = (f: string) => relative(ROOT, f).split(sep).join("/");

describe("clipping bundle boundaries", () => {
  it("imports mediabunny only from the adapter, dynamically", () => {
    const users = SOURCE_FILES.filter((f) => /["']mediabunny["']/.test(readFileSync(f, "utf8")));
    expect(users.map(rel)).toEqual(["lib/clipping/mediabunnyAdapter.ts"]);
    const src = readFileSync(join(ROOT, "lib/clipping/mediabunnyAdapter.ts"), "utf8");
    expect(src).not.toMatch(/^\s*import\s+[^(]*from\s+["']mediabunny["']/m);
    expect(src).toMatch(/import\(\s*["']mediabunny["']\s*\)/);
  });

  it("keeps lib/clipping and components/clipping out of everything outside the Clips area", () => {
    const offenders = SOURCE_FILES.filter((f) => {
      const path = rel(f);
      if (path.startsWith("lib/clipping/") || path.startsWith("components/clipping/")) return false;
      // The future Clips route (Story 31.12) under app/ is the only allowed importer.
      if (/^app\/(.+\/)?clips\//.test(path)) return false;
      return /(lib|components)\/clipping/.test(readFileSync(f, "utf8"));
    });
    expect(offenders.map(rel)).toEqual([]);
  });

  it("loads the worker client only by dynamic import", () => {
    for (const f of SOURCE_FILES) {
      const src = readFileSync(f, "utf8");
      expect(src, rel(f)).not.toMatch(/^\s*import\s[^(]*["']@\/lib\/clipping\/client["']/m);
      expect(src, rel(f)).not.toMatch(/from\s+["']\.\.?\/client["']/);
    }
  });

  it("creates the module worker with the bundler-detectable literal form", () => {
    const src = readFileSync(join(ROOT, "lib/clipping/client.ts"), "utf8");
    expect(src).toMatch(
      /new Worker\(new URL\("\.\/worker\/media\.worker\.ts", import\.meta\.url\), \{\s*type: "module"/,
    );
    expect(src).toMatch(/import "client-only"/);
  });

  it("loads nothing from a third-party CDN", () => {
    const clipping = SOURCE_FILES.filter((f) => /\/clipping\//.test(rel(f)));
    for (const f of clipping) {
      // No absolute URL at all: every asset comes from the app's own origin.
      expect(readFileSync(f, "utf8"), rel(f)).not.toMatch(/https?:\/\//i);
    }
  });
});
