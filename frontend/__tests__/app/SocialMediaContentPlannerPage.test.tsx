import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/app/_components/FaqAccordion", () => ({
  FaqAccordion: ({ items }: { items: Array<{ question: string; answer: string }> }) => (
    <div>
      {items.map((i) => (
        <p key={i.question} data-faq-question={i.question}>
          {i.question} {i.answer}
        </p>
      ))}
    </div>
  ),
}));

import Page, { generateMetadata } from "@/app/(public)/social-media-content-planner/page";
import sitemap from "@/app/sitemap";
import { GET as getLlmsTxt } from "@/app/llms.txt/route";

const SLUG = "/social-media-content-planner";
const PLATFORMS = ["LinkedIn", "X", "Facebook", "Instagram"];
const BANNED = /[—–]|--|!(?!=)|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const TROPES =
  /\b(elevate|unlock|supercharge|unleash|delve|seamless|ultimate|transformative|game-changer|effortless)\b/i;
// Capabilities the product does not have (spec Never list).
const FORBIDDEN =
  /\b(queues?|posting slots?|best time to post suggestions?|drag|tiktok|pinterest|hootsuite|buffer|later alternatives?|bulk|csv)\b/i;
// The one FAQ answer allowed to name unsupported networks, because it denies them.
const DENIAL_QUESTION = "Which networks does it support?";

type LdBlock = Record<string, unknown> & { "@type": string };

function visibleCopy(container: HTMLElement): HTMLElement {
  const copy = container.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("script").forEach((el) => el.remove());
  return copy;
}

function readLd(container: HTMLElement): LdBlock[] {
  return [...container.querySelectorAll('script[type="application/ld+json"]')].map((s) =>
    JSON.parse(s.textContent ?? "{}"),
  );
}

function expectCleanCopy(text: string) {
  expect(text).not.toMatch(BANNED);
  expect(text).not.toMatch(TROPES);
  expect(text).not.toMatch(FORBIDDEN);
}

async function llmsLine(): Promise<string> {
  const txt = await getLlmsTxt().text();
  const line = txt.split("\n").find((l) => l.includes(SLUG));
  expect(line).toBeDefined();
  return line ?? "";
}

describe("Social Media Content Planner feature page", () => {
  it("names the feature, the action and the four platforms in the H1 and title", async () => {
    render(<Page />);
    const h1s = screen.getAllByRole("heading", { level: 1 });
    expect(h1s).toHaveLength(1);
    const h1Text = h1s[0].textContent ?? "";
    expect(h1Text).toMatch(/AI Social Media Content Planner/);
    expect(h1Text).toMatch(/Writes and Schedules Your Week/);
    const meta = await generateMetadata();
    const title = String((meta.title as { absolute: string }).absolute);
    expect(title).toMatch(/Content Planner/);
    for (const p of PLATFORMS) {
      expect(h1Text).toMatch(new RegExp(`\\b${p}\\b`));
      expect(title).toMatch(new RegExp(`\\b${p}\\b`));
    }
    expect(String(meta.alternates?.canonical)).toMatch(new RegExp(`${SLUG}$`));
    const og = meta.openGraph?.images as Array<{ url: string; width: number; height: number }> | undefined;
    expect(og).toBeDefined();
    expect(og?.length).toBeGreaterThan(0);
    expect(og?.[0].width).toBeGreaterThan(0);
    expect(og?.[0].height).toBeGreaterThan(0);
    const tw = meta.twitter?.images as string[] | undefined;
    expect(tw).toBeDefined();
    expect(tw?.length).toBeGreaterThan(0);
    expect(tw?.[0]).toMatch(/^https?:\/\//);
  });

  it("keeps metadata and the llms.txt line within the copy rules", async () => {
    const meta = await generateMetadata();
    const og = (meta.openGraph?.images as Array<{ alt?: string }> | undefined) ?? [];
    expect(og[0]?.alt).toBeTruthy();
    for (const text of [
      String((meta.title as { absolute: string }).absolute),
      String(meta.description),
      String(og[0]?.alt),
      await llmsLine(),
    ]) {
      expectCleanCopy(text);
      expect(text).not.toMatch(/PersonnaPress/);
    }
  });

  it("ships SoftwareApplication, BreadcrumbList and FAQPage JSON-LD", () => {
    const { container } = render(<Page />);
    const ld = readLd(container);
    expect(ld.map((d) => d["@type"])).toEqual(["SoftwareApplication", "BreadcrumbList", "FAQPage"]);
    const [app, crumbs, faq] = ld as Array<Record<string, any>>; // eslint-disable-line @typescript-eslint/no-explicit-any
    expect(app.name).toBe("PersonPress");
    expect(app.alternateName).toBe("PersonnaPress");
    expect(app.applicationCategory).toBe("BusinessApplication");
    expect(app.offers["@type"]).toBe("Offer");
    expect(crumbs.itemListElement).toHaveLength(2);
    expect(crumbs.itemListElement[1].item).toMatch(new RegExp(`${SLUG}$`));
    // The visible FAQ and the FAQPage JSON-LD come from the same array.
    const visibleQuestions = [...container.querySelectorAll("[data-faq-question]")].map((el) =>
      el.getAttribute("data-faq-question"),
    );
    expect(faq.mainEntity.map((q: { name: string }) => q.name)).toEqual(visibleQuestions);
    expect(visibleQuestions.length).toBeGreaterThanOrEqual(6);
    expect(visibleQuestions.length).toBeLessThanOrEqual(8);
  });

  it("sends every Start CTA to /register and links to related feature pages", () => {
    render(<Page />);
    const links = screen.getAllByRole("link");
    const starts = links.filter((a) => /^\s*Start/.test(a.textContent ?? ""));
    expect(starts.length).toBeGreaterThanOrEqual(2);
    for (const a of starts) expect(a.getAttribute("href")).toBe("/register");
    expect(screen.getByRole("link", { name: "brand voice" }).getAttribute("href")).toBe("/brand-voice-generator");
    expect(screen.getByRole("link", { name: "AI Video Clip Maker" }).getAttribute("href")).toBe("/ai-video-clip-maker");
    expect(links.some((a) => a.getAttribute("href") === "/pricing")).toBe(true);
  });

  it("claims only what is built, with no banned characters, tropes or old name", () => {
    const { container } = render(<Page />);
    const copy = visibleCopy(container);
    const visible = copy.textContent ?? "";
    expect(visible).not.toMatch(BANNED);
    expect(visible).not.toMatch(TROPES);
    expect(visible).toMatch(/PersonPress/);
    expect(visible).not.toMatch(/PersonnaPress/);
    // Honest answer on timing: fixed defaults, not a best-time feature.
    expect(visible).toMatch(/Does it pick the best time to post\? No\./);

    // The denial FAQ may name unsupported networks; everything else may not.
    const denial = copy.querySelector(`[data-faq-question="${DENIAL_QUESTION}"]`);
    expect(denial).not.toBeNull();
    expect(denial?.textContent).toMatch(/not supported/);
    // YouTube is supported, but only for Shorts from the person's own media, never as a part of Plan My Week.
    expect(denial?.textContent).toMatch(
      /Plan My Week writes for LinkedIn, X, Facebook and Instagram, and Campaigns can also publish to Threads and YouTube Shorts, .* TikTok and Pinterest are not supported\.$/,
    );
    denial?.remove();
    const youTube = [...copy.querySelectorAll("li, p")].map((el) => el.textContent ?? "").filter((t) => /YouTube|Shorts/.test(t));
    expect(youTube).toEqual([
      expect.stringMatching(/Reels, Stories, Shorts, video, documents and Threads posts come from your own media, not from Plan My Week\./),
      "YouTube: Shorts",
      expect.stringMatching(/video on Threads; Shorts on YouTube\. .*Reels, Stories, Shorts, video, documents and Threads posts are Campaigns/),
    ]);
    expect(copy.textContent ?? "").not.toMatch(FORBIDDEN);

    const ld = readLd(container);
    const faq = ld.find((d) => d["@type"] === "FAQPage") as
      | (LdBlock & { mainEntity: Array<{ name: string }> })
      | undefined;
    expect(faq).toBeDefined();
    if (faq) faq.mainEntity = faq.mainEntity.filter((q) => q.name !== DENIAL_QUESTION);
    expect(JSON.stringify(ld)).not.toMatch(FORBIDDEN);
    expect(JSON.stringify(ld)).not.toMatch(BANNED);
  });

  it("is reachable by a signed-out visitor", async () => {
    vi.stubEnv("JWT_SECRET", "test-only-secret");
    try {
      const { proxy } = await import("@/proxy");
      const { NextRequest } = await import("next/server");
      const res = await proxy(new NextRequest(`http://localhost${SLUG}`));
      expect(res.headers.get("location")).toBeNull();
      expect(res.status).toBeLessThan(300);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("is in the sitemap and llms.txt", async () => {
    const urls = (await sitemap()).map((e) => e.url);
    expect(urls.some((u) => u.endsWith(SLUG))).toBe(true);
    expect(await llmsLine()).toMatch(/Plan My Week/);
  });
});
