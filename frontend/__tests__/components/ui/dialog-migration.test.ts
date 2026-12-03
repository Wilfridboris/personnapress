import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it, expect } from "vitest";

// Every dialog goes through components/ui/Dialog.tsx (Kit 4.4). The sheet and
// drawers listed here move onto it in later stories (s13, s39).
const root = resolve(__dirname, "../../..");
const SCANNED_DIRS = ["app", "components", "hooks", "lib"];
const DIALOG_ROLE_ALLOWED = new Set([
  "components/ui/Dialog.tsx",
  "components/layout/ClientSwitcher.tsx",
  "components/layout/MobileDrawer.tsx",
  "components/roadmap/WeekGrid.tsx",
]);

// Searched strings are built from parts so this file never matches itself.
const NATIVE_CONFIRM = ["window", "confirm"].join(".");
// role="dialog", role='dialog', role={"dialog"}, role={'dialog'} and alertdialog;
// aria-modal in JSX, as an object key or a setAttribute name.
const QUOTE = String.raw`["'\x60]`;
const ROLE_DIALOG = new RegExp(
  ["role", String.raw`\s*=\s*\{?\s*`, QUOTE, "(alert)?dialog", QUOTE].join("")
);
const ARIA_MODAL = new RegExp(["aria", "modal"].join("-"));
const OLD_REANALYZE_TITLE = ["Re-analyze", "voice", "profile"].join(" ");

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

describe("Dialog migration guard (Kit 4.4)", () => {
  it("scans the source tree", () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.some((f) => f.path === "components/ui/Dialog.tsx")).toBe(true);
  });

  it("recognises every way of writing the dialog role", () => {
    const role = ["di", "alog"].join("");
    for (const sample of [
      `role="${role}"`,
      `role='${role}'`,
      `role={"${role}"}`,
      `role={'alert${role}'}`,
      `role = "alert${role}"`,
    ]) {
      expect(ROLE_DIALOG.test(sample)).toBe(true);
    }
    expect(ARIA_MODAL.test(["aria", "modal"].join("-") + "={true}")).toBe(true);
    expect(ARIA_MODAL.test(`"${["aria", "modal"].join("-")}": "true"`)).toBe(true);
  });

  it("never uses the native confirm", () => {
    expect(files.filter((f) => f.source.includes(NATIVE_CONFIRM)).map((f) => f.path)).toEqual([]);
  });

  it("builds dialogs only in Dialog.tsx and the listed sheet and drawers", () => {
    const offenders = files
      .filter((f) => ROLE_DIALOG.test(f.source) || ARIA_MODAL.test(f.source))
      .map((f) => f.path)
      .filter((path) => !DIALOG_ROLE_ALLOWED.has(path));
    expect(offenders).toEqual([]);
  });

  it("has no contradicting re-analyze dialog left", () => {
    expect(files.filter((f) => f.source.includes(OLD_REANALYZE_TITLE)).map((f) => f.path)).toEqual([]);
  });
});
