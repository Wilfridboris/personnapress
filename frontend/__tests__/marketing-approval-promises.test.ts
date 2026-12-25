// @vitest-environment node
import { readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * With Full access an AI agent can approve and publish. So a public sentence
 * that says only the reader approves has to end with UNLESS_FULL_ACCESS. This
 * reads the source of every public page, sentence by sentence.
 */
const ROOT = join(__dirname, "..");
const SKIPPED = [
  // The MCP pages describe both levels, and their own test reads them.
  /[\\/]mcp-server[\\/]/,
  /[\\/]marketing[\\/]mcp[\\/]/,
  // Legal text, kept by the owner.
  /[\\/](privacy|terms)[\\/]/,
];

function sources(path: string): string[] {
  return readdirSync(join(ROOT, path), { recursive: true, encoding: "utf8" })
    .filter((name) => /\.tsx?$/.test(name))
    .map((name) => join(ROOT, path, name));
}

const FILES = [
  join(ROOT, "app", "page.tsx"),
  join(ROOT, "app", "layout.tsx"),
  ...["app/(public)", "app/llms.txt", "app/_components", "components/marketing"].flatMap(sources),
].filter((file) => !SKIPPED.some((skip) => skip.test(file)));

/** Every text in a file: strings, templates with their `${names}`, and the text of an element with what is inside it. */
function texts(file: string): string[] {
  const found: string[] = [];
  const read = (node: ts.Node): string => {
    if (ts.isStringLiteralLike(node)) return node.text;
    if (ts.isTemplateExpression(node)) {
      return node.head.text + node.templateSpans.map((s) => `\${${s.expression.getText()}}${s.literal.text}`).join("");
    }
    if (ts.isJsxText(node)) return node.text.replaceAll("&apos;", "'");
    if (ts.isJsxExpression(node)) return node.expression ? (ts.isIdentifier(node.expression) ? `\${${node.expression.text}}` : read(node.expression)) : "";
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) return node.children.map(read).join("");
    if (ts.isBinaryExpression(node)) return read(node.left) + read(node.right);
    return "";
  };
  const visit = (node: ts.Node) => {
    // Text in an element is read with its neighbours, so a sentence is never cut.
    const text = ts.isJsxText(node) || ts.isJsxExpression(node) ? "" : read(node);
    if (text.trim()) found.push(text);
    ts.forEachChild(node, visit);
  };
  visit(ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX));
  return found;
}

const sentences = (text: string) =>
  text.replace(/\s+/g, " ").split(/(?<=[.?!])\s+(?=[A-Z$"])/).map((s) => s.trim());

/** Says that approval, the last word or the control is the reader's, or that nothing goes out without them. */
const PROMISE =
  /\b(you|your|human)\b[^.]*\b(approv\w+|final say|last word|sign.off|decide what|in control)|\b(approv\w+|control)\b[^.]*\b(by you|yours?)\b|\bnothing\b[^.]*\b(publish\w*|goes|live|scheduled|booked|posted)\b|\bbefore a(ny|nything|\s\w+)\b[^.]*\b(publish\w*|goes|posted|scheduled)\b|\bonly after\b/i;

/**
 * Judged one by one, and true with Full access too. They tell what happens
 * after an approval or what the reader can do, not that nobody else can.
 */
const TRUE_ANYWAY: readonly string[] = [
  // Shown only while the switch is off.
  "You approve everything.",
  // The reader chooses who gets access, and at which level.
  "You stay in control",
  // Until an approval, whoever gives it.
  "Scheduled only after approval",
  "Until then, nothing is booked and nothing goes out.",
  // What the reader can do.
  "Every campaign waits at an approval step, where you can read it, edit it and approve it.",
  "You can read the whole week before a single post is scheduled.",
  "You can edit every post before you approve it.",
  "Before you approve the week you can edit the text of any post, replace its image or upload your own, and remove a post from the week.",
  // Where work is when it has just been made.
  "Choose the platforms, and the clip lands in a Campaign with its post text drafted, waiting for your approval.",
  "${BRAND_NAME} writes the week, sets the times and waits for your approval.",
  // What happens after the reader approves.
  "PersonPress is built on a different bet: when content sounds exactly like you, you approve it.",
  "When you approve it, it publishes.",
  "PersonPress publishes to GitHub, WordPress, Webflow, and a headless API automatically after you approve.",
  "PersonPress extracts your brand voice from your existing content, then turns raw ideas into SEO-structured blog articles and social posts, and publishes to your blog (GitHub, WordPress, Webflow, or headless API) and social channels (X, LinkedIn, Meta) in one workflow after a single approval.",
  "After you approve, the article is stored with a clean slug, full revision history, and SEO metadata.",
  "Turn one brain dump into a week of posts for LinkedIn, X, Facebook and Instagram, written in your voice and scheduled in your client's timezone once you approve them.",
  "AI social media content planner that turns one brain dump into a week of text posts for LinkedIn, X, Facebook and Instagram, with an optional blog post and images, and schedules them once you approve.",
  "In ${BRAND_NAME}, Plan My Week reads one brain dump and writes text posts for LinkedIn, X, Facebook and Instagram in your brand voice, with optional images and an optional blog post, spreads them across the week and schedules them once you approve the plan.",
  "Once the week is approved, ${BRAND_NAME} publishes each post from its servers at the scheduled time, so your computer can be off.",
  "${BRAND_NAME} turns it into a week of posts in your voice, sets the times, and schedules everything the moment you approve.",
  "PersonPress publishes the article and the social posts in one workflow after your single approval.",
  "PersonPress publishes the article to your blog (GitHub, WordPress, Webflow, or the headless API) and the social posts to X, LinkedIn, and Meta in one approval.",
  "PersonPress is built as a complete publish loop: it learns your voice, structures content for SEO, and publishes the article and social posts to your blog and channels automatically after a single approval.",
  "After you approve an article, PersonPress publishes it to your blog and generates LinkedIn, X, and Meta posts from the same piece.",
  "After you approve an article, PersonPress generates social posts for LinkedIn, X, and Meta from the same content and publishes them through your connected accounts.",
  "You review, approve, and it goes live.",
  "When you approve an article, it publishes to their properties, not yours.",
  "When you approve content in PersonPress, it publishes to that client's blog automatically.",
  // Not about approval.
  "Run your own front end and pull approved posts from PersonPress, with no CMS to maintain.",
  "Nothing published yet.",
];

const promises = FILES.flatMap((file) =>
  [...new Set(texts(file).flatMap(sentences))]
    .filter((sentence) => PROMISE.test(sentence))
    .map((sentence) => ({ file: relative(ROOT, file).replaceAll("\\", "/"), sentence })),
);

describe("what the website promises about approval", () => {
  it("names the exception in every sentence that says only the reader approves", () => {
    const open = promises.filter(({ sentence }) => !sentence.includes("${UNLESS_FULL_ACCESS}") && !TRUE_ANYWAY.includes(sentence));
    expect(open).toEqual([]);
  });

  it("keeps no judged sentence that is gone", () => {
    const seen = promises.map(({ sentence }) => sentence);
    expect(TRUE_ANYWAY.filter((sentence) => !seen.includes(sentence))).toEqual([]);
  });

  it("reads every kind of public page", () => {
    const withException = new Set(promises.filter((p) => p.sentence.includes("${UNLESS_FULL_ACCESS}")).map((p) => p.file));
    for (const file of [
      "app/page.tsx",
      "app/llms.txt/route.ts",
      "app/(public)/ai-video-clip-maker/page.tsx",
      "app/(public)/social-media-content-planner/page.tsx",
      "components/marketing/home/Hero.tsx",
      "components/marketing/home/home.data.ts",
      "components/marketing/personas.data.ts",
    ]) {
      expect(withException).toContain(file);
    }
  });
});
