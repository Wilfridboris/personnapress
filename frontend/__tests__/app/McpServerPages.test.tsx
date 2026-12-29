import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import type { AiApp } from "@/lib/aiApps";
import { expectNoSeriousViolations } from "../a11y/axe";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

const BANNED = /[—–]|--|!(?!=)|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const TROPES =
  /\b(elevate|unlock|supercharge|unleash|delve|dive in|seamless(ly)?|ultimate|transformative|paradigm|tapestry|beacon|effortless(ly)?|revolution\w*|game.changer)\b/i;

/** The switch and the API address are read when a module loads, so each test loads them afresh. */
async function load(on: boolean, changeApps?: (apps: readonly AiApp[]) => AiApp[]) {
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", on ? "true" : "false");
  if (changeApps) {
    vi.doMock("@/lib/aiApps", async (original) => {
      const real = await original<typeof import("@/lib/aiApps")>();
      const AI_APPS = changeApps(real.AI_APPS);
      return { ...real, AI_APPS };
    });
  }
  // One after the other: imports that start together can miss the mock above.
  const apps = await import("@/lib/aiApps");
  const data = await import("@/components/marketing/mcp/mcp.data");
  const tools = await import("@/lib/mcpTools");
  const copy = await import("@/lib/aiAgents");
  const page = await import("@/app/(public)/mcp-server/page");
  const guide = await import("@/app/(public)/mcp-server/docs/page");
  return { page, guide, data, copy, tools: tools.MCP_TOOL_GROUPS.flatMap((g) => g.tools), apps: apps.AI_APPS };
}

/** Only these of the apps that sign in have steps; the others wait. */
const signedIn = (...ids: string[]) => (apps: readonly AiApp[]) =>
  apps.map((app) =>
    app.method === "sign_in"
      ? { ...app, steps: ids.includes(app.id) ? [{ text: `Open ${app.id} and sign in.` }] : undefined }
      : app,
  );

const jsonLd = (container: HTMLElement) =>
  [...container.querySelectorAll('script[type="application/ld+json"]')].map((s) => JSON.parse(s.textContent ?? "{}"));

/** What people read: no scripts. */
function visibleText(container: HTMLElement): string {
  const copy = container.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("script").forEach((el) => el.remove());
  return copy.textContent ?? "";
}

/** Prose only: commands have flags with two dashes, and an address may hold the old name. */
function prose(container: HTMLElement): string {
  const copy = container.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('script, code, a[href^="mailto:"]').forEach((el) => el.remove());
  return copy.textContent ?? "";
}

/** The sitemap asks for the blog posts. No test may reach the live site. */
const network = vi.fn(async () => {
  throw new Error("no network in tests");
});

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.com");
  vi.stubEnv("PERSONNAPRESS_DELIVERY_TOKEN", "");
  network.mockClear();
  vi.stubGlobal("fetch", network);
});
afterEach(() => {
  vi.doUnmock("@/lib/aiApps");
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
  expect(network).not.toHaveBeenCalled();
});

describe("switched off", () => {
  it("answers 404 and gives no metadata", async () => {
    const { page, guide } = await load(false);
    for (const { default: Page, generateMetadata } of [page, guide]) {
      expect(() => Page()).toThrow("NEXT_NOT_FOUND");
      expect(await generateMetadata()).toEqual({});
    }
  });

  it("is linked nowhere, and the old promises stand", async () => {
    await load(false);
    const { PublicFooter } = await import("@/components/marketing/PublicFooter");
    const { container } = render(<PublicFooter />);
    expect(container.innerHTML).not.toContain("mcp-server");
    const sitemap = (await import("@/app/sitemap")).default;
    expect(JSON.stringify(await sitemap())).not.toContain("mcp-server");
    const llms = await (await import("@/app/llms.txt/route")).GET().text();
    expect(llms).not.toMatch(/mcp|full access/i);
    const home = await import("@/components/marketing/home/home.data");
    expect(home.HOME_DESCRIPTION).toContain("You approve everything.");
    expect(JSON.stringify(home)).not.toMatch(/full access/i);
  });
});

describe("a production build with the switch on", () => {
  it("stops while a headline names an app nobody can connect", async () => {
    vi.stubEnv("NEXT_PHASE", "phase-production-build");
    await expect(load(true, signedIn("cursor"))).rejects.toThrow(/Claude and ChatGPT cannot connect yet.*lib\/aiApps\.ts/);
    await expect(load(true, signedIn("claude", "cursor"))).rejects.toThrow(/but ChatGPT cannot connect yet/);
    const empty = (apps: readonly AiApp[]) => signedIn("claude")(apps).map((app) => (app.id === "cursor" ? ({ ...app, steps: [] } as AiApp) : app));
    await expect(load(true, empty)).rejects.toThrow(/but ChatGPT and Grok Build \(Cursor\) cannot connect yet/);
  });

  it("goes on with the steps we have, and always with the switch off", async () => {
    vi.stubEnv("NEXT_PHASE", "phase-production-build");
    await expect(load(true)).resolves.toBeDefined();
    await expect(load(false, signedIn())).resolves.toBeDefined();
  });

  it("does not stop local development", async () => {
    vi.stubEnv("NEXT_PHASE", "phase-development-server");
    await expect(load(true, signedIn())).resolves.toBeDefined();
  });

  it("knows every app its headlines name", async () => {
    const { data, apps } = await load(true);
    const headlines = [data.MCP_H1, data.MCP_TITLE, data.GUIDE_H1, data.GUIDE_TITLE].join(" ");
    const named = apps.filter((app) => headlines.replaceAll("Claude Code", "").includes(app.label)).map((app) => app.id);
    expect(data.HEADLINE_APPS).toEqual(named);
  });

  it("stops when a request names a tool the data does not have", async () => {
    const { data } = await load(true);
    expect(() => data.needsFullAccess(["create_campaign", "make_coffee"])).toThrow(/no tool "make_coffee"/);
  });
});

describe("switched on", () => {
  it("is in the footer, the sitemap and llms.txt", async () => {
    await load(true);
    const { PublicFooter } = await import("@/components/marketing/PublicFooter");
    render(<PublicFooter />);
    expect(screen.getByRole("link", { name: "MCP Server" })).toHaveAttribute("href", "/mcp-server");
    expect(screen.getByRole("link", { name: "MCP Setup Guide" })).toHaveAttribute("href", "/mcp-server/docs");
    const entries = (await (await import("@/app/sitemap")).default()).filter((entry) => entry.url.includes("/mcp-server"));
    expect(entries.map((entry) => new URL(entry.url).pathname)).toEqual(["/mcp-server", "/mcp-server/docs"]);
    // The day the content changed, not the day of the build.
    const { GUIDE_MODIFIED } = await import("@/components/marketing/mcp/mcp.data");
    entries.forEach((entry) => expect(entry.lastModified).toBe(GUIDE_MODIFIED));
    const llms = await (await import("@/app/llms.txt/route")).GET().text();
    expect(llms).toContain("/mcp-server)");
    expect(llms).toContain("/mcp-server/docs)");
  });

  it("static, with one title, description and address in every tag", async () => {
    const { page, guide } = await load(true);
    for (const [module, path] of [[page, "/mcp-server"], [guide, "/mcp-server/docs"]] as const) {
      expect(module.dynamic).toBe("force-static");
      const meta = await module.generateMetadata();
      const title = (meta.title as { absolute: string }).absolute;
      expect(title).toMatch(/^MCP Server.*Claude.*ChatGPT.*\| PersonPress$/);
      // Search results cut longer ones.
      expect(title.length).toBeLessThanOrEqual(60);
      expect(meta.description!.length).toBeLessThanOrEqual(160);
      expect(new URL(String(meta.alternates?.canonical)).pathname).toBe(path);
      expect(meta.openGraph).toMatchObject({ title, description: meta.description, url: meta.alternates?.canonical });
      expect(meta.twitter).toMatchObject({ title, description: meta.description });
      expect(meta.openGraph).toMatchObject({ siteName: "PersonPress" });
      const [image] = meta.openGraph!.images as { url: string; alt: string }[];
      expect(meta.twitter!.images).toEqual(meta.openGraph!.images);
      expect(image.url).toMatch(/^https?:\/\/[^/]+\/images\/personpress-opengraph\.png$/);
      expect(image.alt).toBe("The PersonPress logo above the words: Publish the expertise only you have");
      expect(meta.robots).toBeUndefined();
    }
  });

  it("names the feature, the action and the platforms in each H1", async () => {
    const { page, guide } = await load(true);
    const { unmount } = render(<page.default />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/MCP Server That Writes and Plans .* Claude and ChatGPT/);
    unmount();
    render(<guide.default />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/Set Up the PersonPress MCP Server in Claude, ChatGPT/);
  });

  it("sends the action to sign-up with the key that proxy.ts knows", async () => {
    const { page } = await load(true);
    render(<page.default />);
    const links = screen.getAllByRole("link", { name: "Connect your AI app" });
    expect(links).toHaveLength(2);
    // That the browser follows this link and not a prefetched /register is checked in a browser.
    links.forEach((link) => expect(link).toHaveAttribute("href", "/register?next=ai-agents"));
  });

  it("gives search engines the same questions and answers people read", async () => {
    const { page } = await load(true);
    const { container } = render(<page.default />);
    const data = jsonLd(container);
    expect(data.map((d) => d["@type"])).toEqual(["WebPage", "BreadcrumbList", "FAQPage"]);
    const section = screen.getByRole("region", { name: /Questions about AI agents/ });
    const shown = within(section)
      .getAllByRole("button")
      .map((button) => ({
        question: button.textContent,
        answer: document.getElementById(button.getAttribute("aria-controls")!)!.textContent,
      }));
    expect(
      data[2].mainEntity.map((q: { name: string; acceptedAnswer: { text: string } }) => ({
        question: q.name,
        answer: q.acceptedAnswer.text,
      })),
    ).toEqual(shown);
  });

  it("speaks of one product and one maker, the ones the homepage describes", async () => {
    const { page, guide, data } = await load(true);
    const Home = (await import("@/app/page")).default;
    const all = [Home, page.default, guide.default].map((Page) => {
      const { container, unmount } = render(<Page />);
      const found = jsonLd(container);
      unmount();
      return found;
    });
    const byType = (list: Record<string, unknown>[], type: string) => list.find((d) => d["@type"] === type)!;
    const product = byType(all[0], "SoftwareApplication");
    const maker = byType(all[0], "Organization");
    const article = byType(all[2], "TechArticle") as { about: object; author: object; dateModified: string };
    for (const about of [byType(all[1], "WebPage").about, article.about]) {
      expect(about).toMatchObject({ "@id": product["@id"], name: product.name, url: product.url });
    }
    expect(product["@id"]).toMatch(/\/#product$/);
    expect(article.author).toMatchObject({ "@id": maker["@id"], name: maker.name });
    expect(article.dateModified).toBe(data.GUIDE_MODIFIED);
    expect(article.dateModified).toMatch(/^\d{4}-\d\d-\d\d$/);
  });

  it("says under the first button what each app of the headline takes", async () => {
    const { page } = await load(true);
    render(<page.default />);
    const line = screen.getByText("Claude works on every plan. ChatGPT needs a Pro, Business, Enterprise or Edu plan.");
    expect(line.compareDocumentPosition(screen.getByRole("heading", { name: "What you can ask for" }))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("states the limits of the data file, and the same results everywhere", async () => {
    const { page, guide, tools } = await load(true);
    const { MCP_LIMITS } = await import("@/lib/mcpTools");
    const { RESULTS_LINE } = await import("@/components/marketing/mcp/mcp.data");
    expect(tools.find((tool) => tool.name === "get_analytics")!.sentence).toContain(RESULTS_LINE);
    const { unmount, container } = render(<page.default />);
    expect(visibleText(container)).toContain(RESULTS_LINE);
    unmount();
    render(<guide.default />);
    const limits = screen.getByRole("region", { name: "Limits" });
    expect(limits).toHaveTextContent(RESULTS_LINE);
    expect(limits).toHaveTextContent(`${MCP_LIMITS.callsPerMinute} calls a minute, and all of them together ${MCP_LIMITS.accountCallsPerMinute}.`);
    expect(limits).toHaveTextContent(`Up to ${MCP_LIMITS.openLinkImports} imports from links can be open at a time.`);
    const media = screen.getByRole("region", { name: "Images and video" });
    expect(media).toHaveTextContent(`up to ${MCP_LIMITS.imageMb} MB each`);
    expect(media).toHaveTextContent("Video: MP4 or MOV, up to 1 GB each");
  });

  it("names the smaller video limit this site was built with", async () => {
    vi.stubEnv("NEXT_PUBLIC_VIDEO_MAX_MB", "50");
    const { guide } = await load(true);
    render(<guide.default />);
    expect(screen.getByRole("region", { name: "Images and video" })).toHaveTextContent("Video: MP4 or MOV, up to 50 MB each");
  });

  it("says of recordings and clips what the person does and what the app gets", async () => {
    const { guide, data } = await load(true);
    const answer = data.MCP_FAQ.find((q) => q.question === "What does the AI app see?")!.answer;
    expect(answer).toContain("your articles, what is said in your recordings, your results");
    expect(answer).toContain(
      "It does not get the video or the sound of a recording, but it can open a clip you exported once that clip is in a Campaign.",
    );
    expect(data.REQUESTS.find((r) => r.tools.includes("suggest_clips"))!.result).toMatch(
      /You export the clips in PersonPress on your computer\. Then it can make a Campaign.*waits for your review/,
    );
    render(<guide.default />);
    const limits = screen.getByRole("region", { name: "Limits" });
    expect(limits).toHaveTextContent("a search for clips uses one of its suggestion runs. The first few searches that find nothing are given back. A clip is 15 to 90 seconds long.");
    expect(limits).toHaveTextContent("An agent cannot open a new recording or export a clip.");
    const problems = screen.getByRole("region", { name: "Common problems" });
    expect(problems).toHaveTextContent("exported again when its times, captions, pauses or framing change.");
  });

  it("explains a blocked plan in the words of the account page", async () => {
    const { guide, copy } = await load(true);
    render(<guide.default />);
    const problems = screen.getByRole("region", { name: "Common problems" });
    expect(problems).toHaveTextContent(copy.agentsPlanBlockedLine("trial_expired")!);
    expect(problems).toHaveTextContent(copy.agentsPlanBlockedLine("past_due")!);
  });

  it("does not promise that everything replaced can be brought back", async () => {
    const { data } = await load(true);
    const answer = data.MCP_FAQ.find((q) => q.question.includes("change or delete my work"))!.answer;
    expect(answer).toMatch(/earlier versions of an article's text only/);
    expect(answer).toMatch(/each change an agent makes to that text is a version of its own/);
    expect(answer).toMatch(/No agent can delete a Client, an article or your account/);
    expect(answer).toMatch(/brand voice or Campaign text that was replaced cannot be brought back/);
    expect(answer).toMatch(/cancel a schedule.*its address.*hide the article/);
  });

  it("says where Draft only ends for a Campaign, wherever it says what Draft only writes", async () => {
    const { guide, data, tools } = await load(true);
    expect(data.MCP_FAQ.find((q) => q.question.includes("without asking me"))!.answer).toContain(data.DRAFT_EDIT_LINE);
    render(<guide.default />);
    expect(screen.getByRole("region", { name: "Choose what it can do" })).toHaveTextContent(data.DRAFT_EDIT_LINE);
    expect(tools.find((tool) => tool.name === "update_campaign_text")!.sentence).toMatch(/need review and have no scheduled time/);
  });

  it("shows every answer to someone without JavaScript", async () => {
    const { page, data } = await load(true);
    const html = renderToString(<page.default />);
    // The base styles hide [hidden] with !important in a later layer, so this rule wins.
    expect(html).toContain("<noscript><style>@layer theme{[data-faq-panel][hidden]{display:block!important}}</style></noscript>");
    expect(html.match(/data-faq-panel="true"/g)).toHaveLength(data.MCP_FAQ.length);
  });

  it("says what Full access allows and what no agent can do before any question is opened", async () => {
    const { page, copy } = await load(true);
    render(<page.default />);
    const section = screen.getByRole("region", { name: "Where an agent stops" });
    expect(section).toHaveTextContent(/without you checking first/);
    expect(section).toHaveTextContent(copy.FULL_WARNING);
    expect(section).toHaveTextContent(/Draft only is selected unless you change it/);
    expect(section).toHaveTextContent(/Change your password or billing/);
    expect(within(section).getByText("Draft only stops here")).toBeVisible();
    expect(within(section).getByText("Full access stops here")).toBeVisible();
  });

  it("promises only what a tool does, at the level that tool needs", async () => {
    const { page, data, tools } = await load(true);
    const level = new Map(tools.map((tool) => [tool.name, tool.level]));
    for (const { tools: names } of [data.ONE_REQUEST, ...data.REQUESTS, ...data.TRY_IT]) {
      names.forEach((name) => expect(level.has(name), name).toBe(true));
    }
    // What the pages show as Draft only must be: the worked example and the first requests.
    for (const { tools: names } of [data.ONE_REQUEST, ...data.TRY_IT]) {
      names.forEach((name) => expect(level.get(name), name).toBe("draft"));
    }
    render(<page.default />);
    for (const { ask, tools: names } of data.REQUESTS) {
      const row = screen.getByText(`“${ask}”`).closest("li")!;
      const full = names.some((name) => level.get(name) === "full");
      expect(within(row).getByText(full ? "Needs Full access" : "Draft only")).toBeInTheDocument();
    }
  });

  it("says that an agent can schedule an article and give each platform its own time", async () => {
    const { data, tools } = await load(true);
    const article = data.REQUESTS.find((r) => r.tools.includes("schedule_article"))!;
    expect(article.result).toMatch(/stays hidden.*goes live on your site at that time, with no further check/);
    expect(data.REQUESTS.find((r) => r.tools.includes("schedule_campaign"))!.result).toContain("at its own time");
    const level = Object.fromEntries(tools.map((tool) => [tool.name, tool.level]));
    expect([level.create_article, level.publish_article, level.schedule_article, level.cancel_article_schedule]).toEqual([
      "draft", "full", "full", "full",
    ]);
  });

  it("lists every tool of the data file in the guide, with its level", async () => {
    const { guide, tools } = await load(true);
    render(<guide.default />);
    const section = screen.getByRole("region", { name: "Everything an agent can do" });
    const names = [...section.querySelectorAll("code")].map((code) => code.textContent);
    expect(names).toEqual(tools.map((tool) => tool.name));
    expect(new Set(names).size).toBe(names.length);
    for (const tool of tools) {
      const row = within(section).getByText(tool.name).closest("li")!;
      expect(row).toHaveTextContent(tool.sentence);
      expect(within(row).queryByText("Needs Full access") !== null, tool.name).toBe(tool.level === "full");
    }
  });

  it("reads every app and step from lib/aiApps.ts", async () => {
    const { page, guide, apps } = await load(true);
    const { unmount } = render(<page.default />);
    const list = screen.getByRole("region", { name: "Which AI apps work" });
    for (const app of apps) {
      const link = within(list).queryByRole("link", { name: `See the steps for ${app.label}` });
      if (app.steps) expect(link).toHaveAttribute("href", `/mcp-server/docs#${app.id}`);
      else expect(link, app.label).toBeNull();
    }
    unmount();
    const { container } = render(<guide.default />);
    for (const app of apps) {
      const block = screen.getByRole("region", { name: app.label });
      expect(container.querySelector(`[id="${app.id}"]`)).not.toBeNull();
      if (app.steps) app.steps.forEach((step) => expect(block).toHaveTextContent(step.text));
      else expect(block).toHaveTextContent("That is not available yet.");
    }
  });

  const FOUR = ["claude", "chatgpt", "claude-code", "cursor"];
  const appsAnswer = (data: { MCP_FAQ: readonly { question: string; answer: string }[] }) =>
    data.MCP_FAQ.find((q) => q.question === "Which AI apps can I use?")!.answer;

  it.each(FOUR)("shows the sign-in steps of %s without an edit once its entry has them", async (id) => {
    const { page, guide, data, apps, copy } = await load(true, signedIn(id));
    const { label } = apps.find((app) => app.id === id)!;
    const { unmount } = render(<page.default />);
    expect(screen.getByRole("link", { name: `See the steps for ${label}` })).toBeInTheDocument();
    expect(appsAnswer(data).split(". ")[0]).toContain(label);
    // The line names the apps that still wait, and only those.
    const waiting = apps.filter((app) => app.method === "sign_in" && app.id !== id).map((app) => app.label);
    expect(copy.SIGN_IN_PENDING_LINE!.split(" sign")[0]).toBe(`${waiting.slice(0, -1).join(", ")} and ${waiting.at(-1)}`);
    unmount();
    render(<guide.default />);
    const block = screen.getByRole("region", { name: label });
    expect(block).toHaveTextContent(`Open ${id} and sign in.`);
    expect(block).not.toHaveTextContent(/token|not available yet/i);
  });

  it("speaks of tokens only while no app can sign in", async () => {
    const { page, guide, copy } = await load(true, signedIn());
    expect(copy.TOKENS_EMPTY_LINE).toBe("Your AI app needs one to connect.");
    expect(copy.ANY_APP_NEEDS).toBe("Any app that supports remote MCP servers and lets you add an access token.");
    for (const Page of [page.default, guide.default]) {
      const { container, unmount } = render(<Page />);
      expect(prose(container)).not.toMatch(/disconnect the app|connected apps|app that signs in|inside the AI app is not enough/i);
      unmount();
    }
  });

  it("is right about both kinds of access once all four apps sign in", async () => {
    const { page, guide, copy, data } = await load(true);
    expect(copy.SIGN_IN_PENDING_LINE).toBeNull();
    expect(copy.TOKENS_EMPTY_LINE).toBe("Only an app that does not sign in needs one.");
    expect(copy.SECTION_INTRO).toMatch(/^Let Claude, ChatGPT, Claude Code, Grok Build \(Cursor\) or another AI app work/);
    expect(copy.TOKENS_INTRO).toContain("Resetting it ends their access.");
    expect(appsAnswer(data)).toMatch(/^You can connect Claude, ChatGPT, Claude Code and Grok Build \(Cursor\), or another app\./);
    const first = render(<page.default />);
    expect(visibleText(first.container)).not.toMatch(/not available yet/);
    expect(screen.getByRole("region", { name: "Stop it any time" })).toHaveTextContent(
      "Disconnect the app, or revoke its access token.The app loses access right away.",
    );
    expect(visibleText(first.container)).toContain("lets you sign in or add an access token");
    first.unmount();
    const { container } = render(<guide.default />);
    expect(visibleText(container)).not.toMatch(/not available yet/);
    expect(screen.getByRole("region", { name: "Choose what it can do" })).toHaveTextContent(
      "An access token lasts 90 days unless you choose another time. An app that signs in stays connected until you disconnect it, reset your password or do not use it for 90 days. It is also disconnected when one of its keys is used a second time, because someone may have copied it.",
    );
    expect(screen.getByRole("region", { name: "Limits" })).toHaveTextContent("20 active access tokens and 20 connected apps");
    expect(screen.getByRole("region", { name: "Stop access" })).toHaveTextContent(
      /Disconnect the app, or revoke.*Resetting it ends their access.*is not enough\. End the access in your PersonPress account/,
    );
  });

  it.each(["true", "false"])("follows the copy rules in titles, descriptions, llms.txt, the homepage and the planner, switch %s", async (on) => {
    const { page, guide } = await load(on === "true");
    const planner = await import("@/app/(public)/social-media-content-planner/page");
    const home = await import("@/app/page");
    const texts: string[] = [];
    for (const meta of [await page.generateMetadata(), await guide.generateMetadata(), await planner.generateMetadata(), home.metadata]) {
      texts.push(JSON.stringify([meta.title ?? "", meta.description ?? "", meta.openGraph?.title ?? "", meta.openGraph?.description ?? ""]));
    }
    texts.push(await (await import("@/app/llms.txt/route")).GET().text());
    for (const Page of [planner.default as () => React.ReactNode, home.default as () => React.ReactNode]) {
      const { container, unmount } = render(<Page />);
      texts.push(prose(container));
      unmount();
    }
    for (const text of texts) {
      expect(text).not.toMatch(BANNED);
      expect(text).not.toMatch(TROPES);
      expect(text).not.toMatch(/undefined|\$\{|PersonaPress/);
    }
  });

  it("follows the copy rules on both pages", async () => {
    const { page, guide } = await load(true);
    for (const Page of [page.default, guide.default]) {
      const { container, unmount } = render(<Page />);
      const text = prose(container);
      expect(text).not.toMatch(BANNED);
      expect(text).not.toMatch(TROPES);
      expect(text).not.toMatch(/PersonnaPress|PersonaPress|undefined|null|\$\{/);
      expect(text).not.toMatch(/\bdrafts\b/i);
      unmount();
    }
  });

  it("has a target for every link inside the guide and no repeated id", async () => {
    const { page, guide } = await load(true);
    const first = render(<page.default />);
    const wanted = [...first.container.querySelectorAll('a[href*="#"]')].map((a) => a.getAttribute("href")!.split("#")[1]);
    first.unmount();
    const { container } = render(<guide.default />);
    wanted.push(...[...container.querySelectorAll('a[href^="#"]')].map((a) => a.getAttribute("href")!.slice(1)));
    const ids = [...container.querySelectorAll("[id]")].map((el) => el.id);
    expect(ids).toEqual([...new Set(ids)]);
    expect(ids).toEqual(expect.arrayContaining(wanted));
  });

  it("has no serious accessibility violation", async () => {
    const { page, guide } = await load(true);
    for (const Page of [page.default, guide.default]) {
      const { container, unmount } = render(<main><Page /></main>);
      await expectNoSeriousViolations(container);
      unmount();
    }
  });
});

describe("the frame of every public page", () => {
  it("keeps the closed mobile menu out of the tab order", async () => {
    const { PublicHeader } = await import("@/components/marketing/PublicHeader");
    const { container } = render(<PublicHeader />);
    const panel = container.querySelector("#mobile-nav")!;
    expect(panel).toHaveAttribute("inert");
    fireEvent.click(screen.getByRole("button", { name: "Open navigation menu" }));
    expect(panel).not.toHaveAttribute("inert");
  });

  it("puts focus back on the menu button when Escape closes the menu", async () => {
    const { PublicHeader } = await import("@/components/marketing/PublicHeader");
    const { container } = render(<PublicHeader />);
    fireEvent.click(screen.getByRole("button", { name: "Open navigation menu" }));
    const link = container.querySelector<HTMLElement>("#mobile-nav a")!;
    link.focus();
    fireEvent.keyDown(link, { key: "Escape" });
    expect(container.querySelector("#mobile-nav")).toHaveAttribute("inert");
    expect(screen.getByRole("button", { name: "Open navigation menu" })).toHaveFocus();
  });
});

describe("the homepage description", () => {
  it("is short and makes no promise that Full access breaks", async () => {
    await load(true);
    const { HOME_DESCRIPTION } = await import("@/components/marketing/home/home.data");
    expect(HOME_DESCRIPTION).not.toMatch(/approve everything/i);
    expect(HOME_DESCRIPTION.length).toBeLessThanOrEqual(155);
  });
});
