// @vitest-environment node
import { execFileSync } from "child_process";
import { mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "fs";
import { join, resolve } from "path";
import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const ROOT = resolve(__dirname, "../..");
const css = readFileSync(join(ROOT, "app/globals.css"), "utf8");

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...sourceFiles(full));
    else if (/\.(tsx?|jsx?|css)$/.test(name)) out.push(full);
  }
  return out;
}

describe("design tokens in globals.css", () => {
  it("adds paper-deep and removes the duplicate highlight token", () => {
    expect(css).toMatch(/--color-paper-deep:\s*#F0F0ED;/);
    expect(css).toMatch(/--color-highlighter:\s*#FFF1B8;/);
    expect(css).not.toMatch(/--color-highlight:/);
  });

  it("keeps one danger red and the aliases other files still use", () => {
    expect(css.match(/--color-danger:/g)).toHaveLength(1);
    expect(css).toMatch(/--font-heading:/);
    expect(css).toMatch(/--color-success-muted:/);
  });

  it("defines the sentence case label text token", () => {
    expect(css).toMatch(/--text-label:\s*0\.75rem;/);
    expect(css).toMatch(/--text-label--line-height:\s*1\.4;/);
    expect(css).toMatch(/--text-label--font-weight:\s*500;/);
    expect(css).toMatch(/--text-label--letter-spacing:\s*0;/);
  });

  it("has one unlayered focus-visible outline with a white variant on ink surfaces", () => {
    expect(css).toMatch(
      /^:focus-visible\s*\{\s*outline:\s*2px solid var\(--color-ink\);\s*outline-offset:\s*2px;\s*\}/m,
    );
    const INK = String.raw`:is(.bg-ink, [class^="bg-ink/"], [class*=" bg-ink/"], .bg-\[\#111111\], [data-surface="ink"])`;
    const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const rule = (selector: string, colour: string) =>
      new RegExp(
        `${escape(selector)}\\s*\\{\\s*outline-color:\\s*var\\(--color-${colour}\\);`,
      );
    expect(css).toMatch(rule(`${INK} :focus-visible`, "white"));
    expect(css).toMatch(rule(`${INK} [data-surface="light"] :focus-visible`, "ink"));
    expect(css).toMatch(rule(`[data-surface="light"] ${INK} :focus-visible`, "white"));
    // Equal specificity: the nested ink rule must come after the light reset to win.
    expect(css.indexOf(`[data-surface="light"] ${INK}`)).toBeGreaterThan(
      css.indexOf(`${INK} [data-surface="light"]`),
    );
    const beforeFocus = css.slice(0, css.indexOf(":focus-visible {"));
    const opens = (beforeFocus.match(/@layer[^{]*\{/g) ?? []).length;
    expect(opens).toBe(0);
  });
});

describe("source uses one heading face and the highlighter token", () => {
  const files = ["app", "components", "hooks", "lib"].flatMap((d) =>
    sourceFiles(join(ROOT, d)),
  );

  it("has no browser serif heading class", () => {
    // Built from parts so a literal grep of frontend/ for the class finds no match here.
    const serif = new RegExp(`\\b${["font", "serif"].join("-")}\\b`);
    const hits = files.filter((f) => serif.test(readFileSync(f, "utf8")));
    expect(hits).toEqual([]);
  });

  it("has no *-highlight colour utility", () => {
    const pattern = /\b(bg|border|text|ring|outline|fill|stroke|from|via|to|decoration|divide|shadow|accent|caret)-highlight(?![\w-])/;
    const hits = files.filter((f) => pattern.test(readFileSync(f, "utf8")));
    expect(hits).toEqual([]);
  });
});

describe("raw hex className lint rule", () => {
  const eslint = new ESLint({ cwd: ROOT });
  const filePath = join(ROOT, "components", "__design_tokens_probe__.tsx");

  async function restrictedSyntax(code: string) {
    const [result] = await eslint.lintText(code, { filePath });
    return result.messages.filter((m) => m.ruleId === "no-restricted-syntax");
  }

  it("fails a new raw hex className string", async () => {
    const msgs = await restrictedSyntax(
      'export const A = () => <div className="text-[#123456]" />;\n',
    );
    expect(msgs).toHaveLength(1);
    expect(msgs[0].severity).toBe(2);
    expect(msgs[0].message).toMatch(/token class/);
  });

  it("fails raw hex inside a template literal className", async () => {
    const msgs = await restrictedSyntax(
      "export const A = (p: { x: string }) => <div className={`p-2 ${p.x} bg-[#ABCDEF]`} />;\n",
    );
    expect(msgs).toHaveLength(1);
  });

  it("fails raw hex inside a helper call in className", async () => {
    const msgs = await restrictedSyntax(
      'const cn = (...a: string[]) => a.join(" ");\nexport const A = () => <div className={cn("p-2", "border-[#abcdef]")} />;\n',
    );
    expect(msgs).toHaveLength(1);
  });

  it("fails raw hex in a className key of a status map", async () => {
    const msgs = await restrictedSyntax(
      'export const MAP = { ok: { label: "Ok", className: "bg-[#123456] text-ink" } };\n',
    );
    expect(msgs).toHaveLength(1);
  });

  it("fails raw hex in a *ClassName prop", async () => {
    const msgs = await restrictedSyntax(
      'const F = (p: { inputClassName: string }) => <input className={p.inputClassName} />;\nexport const A = () => <F inputClassName="border-[#654321]" />;\n',
    );
    expect(msgs).toHaveLength(1);
  });

  it("ignores raw hex outside class sites", async () => {
    const msgs = await restrictedSyntax('export const COLOUR = "[#123456]";\n');
    expect(msgs).toHaveLength(0);
  });

  it("passes a token class", async () => {
    const msgs = await restrictedSyntax(
      'export const A = () => <div className="bg-paper-deep text-graphite border-ink" />;\n',
    );
    expect(msgs).toHaveLength(0);
  });
}, 60000);

describe("raw hex baseline in eslint-suppressions.json", () => {
  const baseline = JSON.parse(
    readFileSync(join(ROOT, "eslint-suppressions.json"), "utf8"),
  ) as Record<string, Record<string, { count: number }>>;

  it("only baselines the raw hex rule", () => {
    const rules = new Set(Object.values(baseline).flatMap((r) => Object.keys(r)));
    expect([...rules]).toEqual(["no-restricted-syntax"]);
  });

  it("suppresses existing uses but fails one more in the same file", () => {
    const dir = join(ROOT, "__tests__", "lib", "__hex_probe__");
    const rel = "__tests__/lib/__hex_probe__/Probe.tsx";
    const probe = join(ROOT, rel);
    const suppressions = join(dir, "suppressions.json");
    const bin = join(ROOT, "node_modules", "eslint", "bin", "eslint.js");
    const hexLine = (n: number) =>
      `export const A${n} = () => <div className="text-[#12345${n}]" />;\n`;
    const run = () => {
      try {
        execFileSync(
          process.execPath,
          [bin, "--pass-on-unpruned-suppressions", "--suppressions-location", suppressions, "--rule", '{"@typescript-eslint/no-unused-vars":"off"}', rel],
          { cwd: ROOT, stdio: "pipe" },
        );
        return { code: 0, out: "" };
      } catch (e) {
        const err = e as { status?: number | null; stdout?: Buffer };
        return { code: err.status ?? -1, out: err.stdout?.toString() ?? String(e) };
      }
    };
    mkdirSync(dir, { recursive: true });
    try {
      writeFileSync(
        suppressions,
        JSON.stringify({ [rel]: { "no-restricted-syntax": { count: 1 } } }),
      );
      writeFileSync(probe, hexLine(1));
      const baselined = run();
      expect(baselined.code).toBe(0);

      writeFileSync(probe, hexLine(1) + hexLine(2));
      const added = run();
      expect(added.code).not.toBe(0);
      expect(added.out).toMatch(/no-restricted-syntax/);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }, 120000);
});
