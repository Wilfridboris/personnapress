import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Loading placeholders go through components/ui/Skeleton.tsx (Kit 4.9): it is
// the only file that pulses. Every main section has a loading.tsx and an
// error.tsx; child routes shaped differently from their section have their own
// loading.tsx; app/(app)/error.tsx catches the routes without an error.tsx.
const root = resolve(__dirname, "../../..");
const SCANNED_DIRS = ["app", "components", "hooks", "lib"];
const PULSE_ALLOWED = new Set(["components/ui/Skeleton.tsx"]);
const SECTIONS = [
  "dashboard",
  "campaigns",
  "campaigns/[id]",
  "articles",
  "calendar",
  "clients/[id]",
  "clients/[id]/clips",
  "roadmap",
  "analytics",
  "account",
];
// Child routes whose page is shaped differently from the section's skeleton.
const CHILD_LOADING = [
  "campaigns/new",
  "roadmap/new",
  "roadmap/[id]/review",
  "clients/[id]/connections",
  "clients/[id]/voice",
  "clients/new",
  "account/support",
  "account/ai-agents",
];
// Section error files plus the catch-all at the (app) root.
const ERROR_FILES = [...SECTIONS.map((s) => `app/(app)/${s}/error.tsx`), "app/(app)/error.tsx"];

// Built from parts so this file never matches itself.
const PULSE = ["animate", "pulse"].join("-");

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      out.push(...sourceFiles(full));
    } else if (/\.(ts|tsx|css)$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

const files = SCANNED_DIRS.filter((dir) => existsSync(resolve(root, dir)))
  .flatMap((dir) => sourceFiles(resolve(root, dir)))
  .map((full) => ({
    path: relative(root, full).split("\\").join("/"),
    source: readFileSync(full, "utf8"),
  }));

describe("Skeleton migration guard (Kit 4.9)", () => {
  it("scans the source tree", () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.some((f) => f.path === "components/ui/Skeleton.tsx")).toBe(true);
  });

  it("pulses only in components/ui/Skeleton.tsx", () => {
    const offenders = files
      .filter((f) => f.source.includes(PULSE))
      .map((f) => f.path)
      .filter((path) => !PULSE_ALLOWED.has(path));
    expect(offenders).toEqual([]);
  });

  it("still finds the pulse in Skeleton.tsx", () => {
    const skeleton = files.find((f) => f.path === "components/ui/Skeleton.tsx");
    expect(skeleton?.source.includes(PULSE)).toBe(true);
  });

  it("gives every main section a loading.tsx and an error.tsx", () => {
    const missing = SECTIONS.flatMap((section) =>
      ["loading.tsx", "error.tsx"]
        .map((file) => `app/(app)/${section}/${file}`)
        .filter((path) => !existsSync(resolve(root, path)))
    );
    expect(missing).toEqual([]);
  });

  it("gives each differently shaped child route its own loading.tsx", () => {
    const missing = CHILD_LOADING.map((route) => `app/(app)/${route}/loading.tsx`).filter(
      (path) => !existsSync(resolve(root, path))
    );
    expect(missing).toEqual([]);
  });

  it("makes every error.tsx, including the catch-all, a thin client file using SectionError", () => {
    const wrong = ERROR_FILES.filter((path) => {
      if (!existsSync(resolve(root, path))) return true;
      const source = readFileSync(resolve(root, path), "utf8");
      return !(
        /^["']use client["']/.test(source) &&
        source.includes("SectionError") &&
        !source.includes("<ErrorState")
      );
    });
    expect(wrong).toEqual([]);
  });

  it("finds no other error.tsx under app/(app) that skips SectionError", () => {
    const others = files
      .filter((f) => f.path.startsWith("app/(app)/") && f.path.endsWith("/error.tsx"))
      .filter((f) => !f.source.includes("SectionError"))
      .map((f) => f.path);
    expect(others).toEqual([]);
  });

  it("keeps the deleted placeholders deleted", () => {
    expect(existsSync(resolve(root, "components/layout/SidebarSkeleton.tsx"))).toBe(false);
    expect(existsSync(resolve(root, "components/clients/ClientCardSkeleton.tsx"))).toBe(false);
  });
});
