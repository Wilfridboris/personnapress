import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/app/_components/FaqAccordion", () => ({
  FaqAccordion: ({ items }: { items: Array<{ question: string; answer: string }> }) => (
    <div>
      {items.map((i) => (
        <p key={i.question}>
          {i.question} {i.answer}
        </p>
      ))}
    </div>
  ),
}));

import Page, { generateMetadata } from "@/app/(public)/ai-video-clip-maker/page";
import sitemap from "@/app/sitemap";
import { CLIP_MAX_SECONDS, CLIP_MIN_SECONDS } from "@/lib/clipping/clipRange";
import { CAPTION_STYLES } from "@/lib/clipping/captions/styles";

const BANNED = /[—–]|--|!(?!=)|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const TROPES = /\b(elevate|unlock|supercharge|unleash|delve|dive in|seamless|ultimate|transformative|paradigm|tapestry|beacon)\b/i;
// Only what is built today (Story 31.12): no cloud render, no hands-off mode, no YouTube import, no TikTok or Shorts.
const UNBUILT = /tiktok|shorts|youtube|cloud render|hands-off|automatic(ally)? (post|clip)|on your phone/i;

describe("AI Video Clip Maker feature page", () => {
  it("names the feature, the action and the platforms in the H1 and title", async () => {
    render(<Page />);
    const h1 = screen.getByRole("heading", { level: 1 });
    // Feature + Action + Platform, in both the H1 and the title.
    const h1Text = h1.textContent ?? "";
    expect(h1Text).toMatch(/AI Video Clip Maker/);
    expect(h1Text).toMatch(/Turns Long Recordings Into Vertical Clips/);
    expect(h1Text).toMatch(/Instagram, LinkedIn and X/);
    const meta = await generateMetadata();
    const title = String((meta.title as { absolute: string }).absolute);
    expect(title).toMatch(/AI Video Clip Maker/);
    expect(title).toMatch(/Turn Recordings Into Clips/);
    expect(title).toMatch(/Instagram, LinkedIn and X/);
    expect(meta.alternates?.canonical).toMatch(/\/ai-video-clip-maker$/);
  });

  it("claims only what is built, with no banned characters or tropes", () => {
    const { container } = render(<Page />);
    const text = container.textContent ?? "";
    expect(text).not.toMatch(BANNED);
    expect(text).not.toMatch(TROPES);
    expect(text).not.toMatch(UNBUILT);
    expect(text).toMatch(/desktop Chrome or Edge/);
    expect(text).toMatch(/PersonPress/);
    expect(text).not.toMatch(/PersonaPress/);
    // The old name lives only in JSON-LD alternateName, never in what people read.
    const copy = container.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("script").forEach((el) => el.remove());
    const visible = copy.textContent ?? "";
    expect(visible).toMatch(/PersonPress/);
    expect(visible).not.toMatch(/PersonnaPress/);
    const ld = [...container.querySelectorAll('script[type="application/ld+json"]')].map((s) => JSON.parse(s.textContent ?? "{}"));
    expect(ld.map((d) => d["@type"])).toEqual(["SoftwareApplication", "FAQPage"]);
    expect(JSON.stringify(ld)).not.toMatch(UNBUILT);
  });

  it("states the numbers the product uses", () => {
    const { container } = render(<Page />);
    const text = container.textContent ?? "";
    expect(text).toContain(`between ${CLIP_MIN_SECONDS} and ${CLIP_MAX_SECONDS} seconds`);
    const words = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight"];
    expect(text).toContain(`${words[Object.keys(CAPTION_STYLES).length]} styles`);
  });

  it("says how long a posted clip is kept (Story 36-9)", () => {
    const { container } = render(<Page />);
    expect(container.textContent).toContain(
      "We delete the video from our storage 7 days after it is posted everywhere you chose, and the finished export of that clip goes with it, so keep your own copy. This does not change the posts on your social accounts. A clip you have not posted yet is kept.",
    );
  });

  it("is in the sitemap", async () => {
    const urls = (await sitemap()).map((e) => e.url);
    expect(urls.some((u) => u.endsWith("/ai-video-clip-maker"))).toBe(true);
  });
});
