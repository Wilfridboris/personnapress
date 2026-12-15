import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import ts from "typescript";
import { describe, it, expect } from "vitest";

// Kit section 1 (Glossary): one name per concept. Retired names must not come
// back in what people read in the logged-in app. Only text tokens are read
// (strings, template parts and JSX text, found with the TypeScript parser),
// so comments and code names may still mention the old names. Public
// marketing and SEO pages are out of scope (they keep their own copy).
const root = resolve(__dirname, "../../..");
const SCANNED_DIRS = ["app", "components", "lib", "hooks"];

// Public marketing, SEO and root metadata: not logged-in code.
const EXCLUDED_PREFIXES = [
  "app/(public)/",
  "components/marketing/",
  "app/github-publisher/",
  "app/llms.txt/",
];
const EXCLUDED_FILES = new Set(["app/page.tsx", "app/layout.tsx", "app/sitemap.ts", "app/robots.ts"]);

/**
 * A retired phrase, built from parts so this file never matches itself.
 * Matching ignores case unless `exact` is set: an exact phrase differs from
 * its replacement only by case ("Brand Voice" vs "Brand voice"), or its
 * lower-case form is a stored value ("accepted", "roadmap"), or the retired
 * thing is a title or button while the lower-case words are plain prose
 * ("all platform connections", "until you choose a plan").
 */
interface Retired {
  phrase: string;
  exact?: boolean;
}

/** The former product name, built from parts like every phrase here. */
const OLD_BRAND = ["Person", "na", "Press"].join("");

const RETIRED: Retired[] = [
  // s14: notes, Campaign and Post names.
  { phrase: ["Brain", "dump"].join(" ") },
  { phrase: ["Social", "Campaign"].join(" ") },
  { phrase: ["Campaign", "Review"].join(" ") },
  { phrase: ["Untitled", "post"].join(" ") },
  { phrase: ["social", "posts"].join(" ") },
  { phrase: ["Blog", "post"].join(" "), exact: true },
  // s15: Blog, Plan My Week, Brand voice, Connections, Clips, Platform and upgrade names.
  { phrase: ["Article", "Manager"].join(" ") },
  { phrase: ["My", "Blog"].join(" ") },
  { phrase: ["Headless", "Blog"].join(" ") },
  { phrase: ["delivery", "API"].join(" ") },
  { phrase: ["Platform", "Connections"].join(" "), exact: true },
  { phrase: ["Brand", "Voice"].join(" "), exact: true },
  { phrase: ["Re", "analyze"].join("-") },
  { phrase: ["Re", "analysis"].join("-") },
  { phrase: ["Re", "scan"].join("-") },
  { phrase: ["Re", "scan"].join("") },
  { phrase: ["Re", "learning"].join("") },
  { phrase: ["Road", "map"].join(""), exact: true },
  { phrase: ["Accep", "ted"].join(""), exact: true },
  { phrase: ["X", "(Twitter)"].join(" ") },
  { phrase: ["Upgrade", "your", "plan"].join(" ") },
  { phrase: ["Upgrade", "plan"].join(" ") },
  { phrase: ["Upgrade", "now"].join(" ") },
  { phrase: ["Choose", "a", "plan"].join(" "), exact: true },
  { phrase: ["/", "pricing"].join("") },
  // Brand rollout: the product is PersonPress now.
  { phrase: OLD_BRAND, exact: true },
];

// Uses the parser cannot tell from retired text. Each entry: path, phrase, reason.
const ALLOWED: { path: string; phrase: string; reason: string }[] = [
  { path: "lib/brand.ts", phrase: OLD_BRAND, reason: "LEGACY_BRAND_NAME, the JSON-LD alternateName" },
  {
    path: "lib/clipping/captions/fonts.ts",
    phrase: OLD_BRAND,
    reason: "CAPTION_FONT_FAMILY, a font alias baked into exported clips",
  },
];

const TEXT_KINDS = new Set<ts.SyntaxKind>([
  ts.SyntaxKind.StringLiteral,
  ts.SyntaxKind.NoSubstitutionTemplateLiteral,
  ts.SyntaxKind.TemplateHead,
  ts.SyntaxKind.TemplateMiddle,
  ts.SyntaxKind.TemplateTail,
  ts.SyntaxKind.JsxText,
]);

/**
 * The text people can read in a source file: every string, template part and
 * JSX text token, one per line. Comments are trivia and never tokens, so
 * "image/*" and "a // b" stay whole.
 */
function renderedText(source: string, fileName = "x.tsx"): string {
  const file = ts.createSourceFile(fileName, source, ts.ScriptTarget.Latest, false);
  const out: string[] = [];
  const visit = (node: ts.Node) => {
    if (node.kind >= ts.SyntaxKind.FirstJSDocNode && node.kind <= ts.SyntaxKind.LastJSDocNode) return;
    if (TEXT_KINDS.has(node.kind)) out.push(node.getText(file));
    for (const child of node.getChildren(file)) visit(child);
  };
  visit(file);
  return out.join("\n");
}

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
  .map((full) => relative(root, full).split("\\").join("/"))
  .filter((path) => !EXCLUDED_FILES.has(path) && !EXCLUDED_PREFIXES.some((p) => path.startsWith(p)))
  .map((path) => ({ path, source: renderedText(readFileSync(resolve(root, path), "utf8"), path) }));

/** The phrase with each letter as a class of both cases, unless exact. */
function phraseSource({ phrase, exact }: Retired): string {
  return [...phrase]
    .map((ch) => {
      if (/[.*+?^${}()|[\]\\]/.test(ch)) return `\\${ch}`;
      if (exact || ch.toLowerCase() === ch.toUpperCase()) return ch;
      return `[${ch.toLowerCase()}${ch.toUpperCase()}]`;
    })
    .join("");
}

// A phrase inside a code name in a string (a key such as "handleRescan" or
// "RelearningStatus") is not text: a match must not follow a name character,
// nor run on into a camelCase part. "Rescanned" is still caught. For "/pricing"
// a preceding letter means another site's page, which is not ours.
const PATTERNS = new Map(
  RETIRED.map((r) => [r.phrase, new RegExp(`(?<![A-Za-z0-9_$])${phraseSource(r)}(?![A-Z0-9_$])`)]),
);

function findings(path: string, text: string): string[] {
  return RETIRED.map((r) => r.phrase)
    .filter((phrase) => PATTERNS.get(phrase)!.test(text))
    .filter((phrase) => !ALLOWED.some((a) => a.path === path && a.phrase === phrase))
    .map((phrase) => `${path}: ${phrase}`);
}

const check = (source: string) => findings("x.tsx", renderedText(source));

describe("Glossary copy guard (Kit section 1)", () => {
  it("scans the logged-in source tree and skips public pages", () => {
    expect(files.length).toBeGreaterThan(50);
    expect(files.some((f) => f.path === "app/(app)/campaigns/new/page.tsx")).toBe(true);
    expect(files.some((f) => f.path.startsWith("app/(public)/"))).toBe(false);
    expect(files.some((f) => f.path.startsWith("components/marketing/"))).toBe(false);
  });

  it("catches a retired phrase in JSX and strings and ignores it in comments", () => {
    const phrase = ["Brain", "Dump"].join(" ");
    expect(check(`<h1>${phrase}</h1>`)).toEqual([`x.tsx: ${["Brain", "dump"].join(" ")}`]);
    expect(check(`const t = "${phrase}";`)).toHaveLength(1);
    expect(check(`<Field label={\`${phrase} \${n}\`} />`)).toHaveLength(1);
    expect(check(`// ${phrase}\n/* ${phrase} */\nconst a = <p>{/* ${phrase} */}</p>;\n/** ${phrase} */\nfunction f() {}`)).toEqual([]);
  });

  it("keeps strings whole that look like comments", () => {
    const phrase = ["Brain", "Dump"].join(" ");
    expect(renderedText(`const a = "image/*"; const b = "${phrase}"; const c = "*/";`)).toContain(phrase);
    expect(check(`const a = "image/*";\nconst b = "${phrase}";\nconst c = "x */ y";`)).toHaveLength(1);
    expect(renderedText(`const s = "a // b";`)).toContain("a // b");
    expect(check(`const s = "a // ${phrase}";`)).toHaveLength(1);
    expect(check(`const u = <p>See https://example.com // ${phrase}</p>;`)).toHaveLength(1);
  });

  it("matches without regard to case, except where case is the change", () => {
    const rescan = ["re", "scan"].join("");
    const upgrade = ["upgrade", "plan"].join(" ");
    expect(check(`<button>${rescan}</button>`)).toEqual([`x.tsx: ${["Re", "scan"].join("")}`]);
    expect(check(`<button>${["re", "scan"].join("-")}</button>`)).toHaveLength(1);
    expect(check(`<a>${upgrade}</a>`)).toHaveLength(1);
    expect(check(`<h1>${["Brand", "voice"].join(" ")}</h1>`)).toEqual([]);
    expect(check(`<h1>${["Brand", "Voice"].join(" ")}</h1>`)).toHaveLength(1);
    expect(check(`const s = "${["accep", "ted"].join("")}";`)).toEqual([]);
    expect(check(`<span>${["Accep", "ted"].join("")}</span>`)).toHaveLength(1);
  });

  it("catches the old brand name in text but not lower-case keys", () => {
    expect(check(`<p>Welcome to ${OLD_BRAND}</p>`)).toEqual([`x.tsx: ${OLD_BRAND}`]);
    expect(check(`const k = "${OLD_BRAND.toLowerCase()}:media-staging:";`)).toEqual([]);
    expect(findings("lib/brand.ts", `"${OLD_BRAND}"`)).toEqual([]);
  });

  it("tells code names from text", () => {
    const rescan = ["Re", "scan"].join("");
    const relearning = ["Re", "learning"].join("");
    expect(check(`function handle${rescan}() {}`)).toEqual([]);
    expect(check(`const [a, set${rescan}Failed] = useState(false); if (${relearning.toLowerCase()}) {}`)).toEqual([]);
    expect(check(`const k = "handle${rescan}"; type T = "${relearning}Status";`)).toEqual([]);
    expect(check(`import { ${["Road", "map"].join("")}List } from "x"; const q = ["${["road", "map"].join("")}", id];`)).toEqual([]);
    expect(check(`<p>${relearning} voice</p>`)).toHaveLength(1);
    expect(check(`<p>${rescan}ned</p>`)).toHaveLength(1);
  });

  it("catches every way of linking to the pricing page", () => {
    const pricing = ["/", "pricing"].join("");
    for (const source of [
      `<Link href="${pricing}">Plans</Link>`,
      `<Link href='${pricing}'>Plans</Link>`,
      `<Link href={"${pricing}"}>Plans</Link>`,
      `<Link href={\`${pricing}\`}>Plans</Link>`,
      `<Link href={\`${pricing}#\${id}\`}>Plans</Link>`,
      `router.push("${pricing}");`,
    ]) {
      expect(check(source)).toEqual([`x.tsx: ${pricing}`]);
    }
    expect(check(`const u = "https://example.com${pricing}";`)).toEqual([]);
    expect(check(`const u = "${pricing}-faq";`)).toHaveLength(1);
  });

  it("finds no retired phrase in rendered text", () => {
    const offenders = files.flatMap((f) => findings(f.path, f.source));
    expect(offenders).toEqual([]);
  });

  it("keeps the allow list honest: every entry still matches", () => {
    const stale = ALLOWED.filter((a) => {
      const file = files.find((f) => f.path === a.path);
      return !file || !PATTERNS.get(a.phrase)?.test(file.source);
    });
    expect(stale).toEqual([]);
  });
});
