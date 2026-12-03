import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it, expect } from "vitest";

const root = resolve(__dirname, "../..");

function sourceFiles(dir: string): string[] {
  const abs = resolve(root, dir);
  if (!existsSync(abs)) return [];
  const out: string[] = [];
  for (const name of readdirSync(abs)) {
    const full = join(abs, name);
    if (statSync(full).isDirectory()) out.push(...sourceFiles(relative(root, full)));
    else if (/\.(ts|tsx)$/.test(name)) out.push(full);
  }
  return out;
}

function rel(file: string): string {
  return relative(root, file).split("\\").join("/");
}

// Built from parts so this file never matches its own search.
const MAP_NAME = ["STATUS", "CONFIG"].join("_");
const OLD_BADGE = ["Subscription", "Status", "Badge"].join("");
const DRAFT = ["Dr", "aft"].join("");

const SOURCE = ["app", "components", "hooks", "lib"].flatMap(sourceFiles);

describe("one status set", () => {
  it("keeps the status map only in lib/status.ts", () => {
    const matches = SOURCE.filter((f) => readFileSync(f, "utf8").includes(MAP_NAME)).map(rel);
    expect(matches).toEqual(["lib/status.ts"]);
  });

  it("has removed the old subscription badge", () => {
    expect(existsSync(resolve(root, `components/ui/${OLD_BADGE}.tsx`))).toBe(false);
    const matches = SOURCE.filter((f) => readFileSync(f, "utf8").includes(OLD_BADGE)).map(rel);
    expect(matches).toEqual([]);
  });

  it("never calls an article a draft in the article UI", () => {
    const files = ["app/(app)/blog", "app/(app)/articles", "components/blog"].flatMap(sourceFiles);
    expect(files.length).toBeGreaterThan(0);
    const matches = files.filter((f) => readFileSync(f, "utf8").includes(DRAFT)).map(rel);
    expect(matches).toEqual([]);
  });
});
