import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import type { ReactNode } from "react";
import {
  ACCESS_LIMIT_LINE,
  DRAFT_EDIT_LINE,
  GUIDE_DESCRIPTION,
  GUIDE_H1,
  GUIDE_MODIFIED,
  GUIDE_TITLE,
  LIFETIME_LINE,
  PROBLEMS,
  REMOVE_ACCESS_LINE,
  RESULTS_LINE,
  STOP_LINES,
  TRY_IT,
  appNeeds,
} from "@/components/marketing/mcp/mcp.data";
import { APP_URL, ORGANIZATION_JSON_LD, PRODUCT_JSON_LD, breadcrumbJsonLd, mcpPageMetadata } from "@/components/marketing/mcp/metadata";
import { ConnectCta, INLINE_LINK, JsonLd, STANDALONE_LINK } from "@/components/marketing/mcp/ui";
import { CodeBlock } from "@/components/ui/CodeBlock";
import {
  ACCESS_QUESTION,
  ACCESS_SHEET_NOTE,
  DRAFT_HINT,
  DRAFT_LABEL,
  FULL_HINT,
  FULL_LABEL,
  FULL_WARNING,
  NEVER_LINE,
  SIGN_IN_READY,
  TOKENS_INTRO,
  TOKEN_SAFETY_LINE,
} from "@/lib/aiAgents";
import { AI_AGENTS_HREF, MCP_GUIDE_HREF, MCP_PAGE_HREF, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { AI_APPS, MCP_SERVER_URL, TOKEN_PLACEHOLDER, appSteps, notYetLine, type AiApp } from "@/lib/aiApps";
import { BRAND_NAME } from "@/lib/brand";
import { MCP_LIMITS, MCP_TOOL_GROUPS } from "@/lib/mcpTools";
import { videoMaxLabel } from "@/lib/videoLimit";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  if (!aiAgentsEnabled()) return {};
  return mcpPageMetadata(MCP_GUIDE_HREF, GUIDE_TITLE, GUIDE_DESCRIPTION);
}

const jsonLdTechArticle = {
  "@context": "https://schema.org",
  "@type": "TechArticle",
  headline: GUIDE_H1,
  description: GUIDE_DESCRIPTION,
  url: `${APP_URL}${MCP_GUIDE_HREF}`,
  dateModified: GUIDE_MODIFIED,
  about: PRODUCT_JSON_LD,
  author: ORGANIZATION_JSON_LD,
};

const SECTIONS = {
  before: "Before you start",
  connect: "Connect your AI app",
  levels: "Choose what it can do",
  "try-it": "Try it",
  media: "Images and video",
  tools: "Everything an agent can do",
  limits: "Limits",
  "stop-access": "Stop access",
  problems: "Common problems",
} as const;

type SectionId = keyof typeof SECTIONS;

/** Clears the sticky header when a link lands on it. */
const TARGET = "scroll-mt-24";
const TEXT = "max-w-prose text-base leading-relaxed text-ink text-pretty";
const LIST = "max-w-prose list-disc space-y-2 pl-5 text-base leading-relaxed text-ink marker:text-graphite";
const H3 = "font-display text-xl font-bold text-ink";

function Section({ id, children }: { id: SectionId; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="border-t border-border py-12">
      <h2 id={id} className={`${TARGET} mb-5 font-display text-3xl font-bold leading-tight text-ink text-balance`}>
        {SECTIONS[id]}
      </h2>
      {children}
    </section>
  );
}

function Contents({ labelledBy, className }: { labelledBy: string; className: string }) {
  return (
    <nav aria-labelledby={labelledBy}>
      <p id={labelledBy} className="mb-2 font-body text-sm font-semibold text-ink">
        On this page
      </p>
      <ul className={className}>
        {Object.entries(SECTIONS).map(([id, label]) => (
          <li key={id}>
            <a href={`#${id}`} className={`${STANDALONE_LINK} text-sm`}>
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** One app: its steps, straight from `lib/aiApps.ts`, or one sentence while it has none. */
function AppBlock({ app }: { app: AiApp }) {
  const steps = appSteps(app);
  return (
    <section aria-labelledby={app.id} className="border-t border-ink py-8 last:pb-0">
      <h3 id={app.id} className={`${TARGET} ${H3} mb-2`}>
        {app.label}
      </h3>
      <p className="max-w-prose text-base leading-relaxed text-graphite text-pretty">{appNeeds(app)}</p>
      {steps ? (
        <ol className="mt-5 max-w-2xl list-decimal space-y-6 pl-5 text-base leading-relaxed text-ink marker:font-semibold">
          {steps.map((step) => (
            <li key={step.text} className="pl-1">
              <p className="text-pretty">{step.text}</p>
              {step.createToken && (
                <Link href={`${AI_AGENTS_HREF}?app=${app.id}`} prefetch={false} className={STANDALONE_LINK}>
                  Open AI agents in your account
                </Link>
              )}
              {step.snippets?.map((snippet) => (
                <CodeBlock
                  key={snippet.label}
                  label={snippet.label}
                  hint={snippet.hint}
                  value={snippet.build(TOKEN_PLACEHOLDER)}
                  className="mt-3"
                />
              ))}
            </li>
          ))}
        </ol>
      ) : (
        <p className={`${TEXT} mt-3`}>{notYetLine([app])}</p>
      )}
      {steps && app.method === "token" && <p className={`${TEXT} mt-5`}>{TOKEN_SAFETY_LINE}</p>}
      {app.guideUrl && (
        <p className="mt-3">
          <a href={app.guideUrl} target="_blank" rel="noopener noreferrer" className={STANDALONE_LINK}>
            {app.label}&apos;s own guide <span className="sr-only">(opens in a new tab)</span>
          </a>
        </p>
      )}
    </section>
  );
}

export default function McpGuidePage() {
  if (!aiAgentsEnabled()) notFound();

  return (
    <>
      <JsonLd
        data={breadcrumbJsonLd([
          ["MCP server", MCP_PAGE_HREF],
          ["Setup guide", MCP_GUIDE_HREF],
        ])}
      />
      <JsonLd data={jsonLdTechArticle} />

      <div className="mx-auto max-w-6xl py-4 md:px-2 md:py-8 lg:grid lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-16">
        <div className="hidden lg:block">
          <div className="sticky top-24">
            <Contents labelledBy="contents-side" className="flex flex-col" />
          </div>
        </div>

        <article className="min-w-0">
          <header className="mb-12">
            <Link href={MCP_PAGE_HREF} className={`${STANDALONE_LINK} mb-4 text-sm`}>
              About the {BRAND_NAME} MCP server
            </Link>
            <h1 className="mb-6 font-display text-4xl font-bold leading-[1.1] tracking-tight text-ink text-balance break-words sm:text-5xl">
              {GUIDE_H1}
            </h1>
            <p className="max-w-prose text-lg leading-relaxed text-graphite text-pretty">
              Connect an AI app you use, choose what it can do, and send it a first request. You copy and paste, and
              you write no code.
            </p>
            <p className="mt-4 text-sm text-graphite">
              Updated{" "}
              <time dateTime={GUIDE_MODIFIED}>
                {new Intl.DateTimeFormat("en-GB", { dateStyle: "long", timeZone: "UTC" }).format(new Date(GUIDE_MODIFIED))}
              </time>
            </p>
            <div className="mt-8 lg:hidden">
              <Contents labelledBy="contents-top" className="flex flex-wrap gap-x-6" />
            </div>
          </header>

          <Section id="before">
            <ul className={LIST}>
              <li>
                A {BRAND_NAME} account with a verified email. Connecting an AI app is part of every plan and of the free
                trial.
              </li>
              <li>One of the AI apps below. It is a separate product with its own plan.</li>
              <li>The server URL. Every app connects to the same one.</li>
            </ul>
            <CodeBlock label="Server URL" value={MCP_SERVER_URL} className="mt-5 max-w-2xl" />
            <div className="mt-8">
              <ConnectCta />
            </div>
          </Section>

          <Section id="connect">
            <nav aria-label="AI apps" className="mb-6">
              <ul className="flex flex-wrap gap-x-6">
                {AI_APPS.map((app) => (
                  <li key={app.id}>
                    <a href={`#${app.id}`} className={STANDALONE_LINK}>
                      {app.label}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
            {AI_APPS.map((app) => (
              <AppBlock key={app.id} app={app} />
            ))}
          </Section>

          <Section id="levels">
            <p className={TEXT}>
              While you connect an app, {BRAND_NAME} asks: &ldquo;{ACCESS_QUESTION}&rdquo; {DRAFT_LABEL} is selected
              unless you change it.
            </p>
            <dl className="mt-6 max-w-prose space-y-5 text-base leading-relaxed text-ink">
              <div>
                <dt className="font-semibold">{DRAFT_LABEL}</dt>
                <dd className="text-pretty">{DRAFT_HINT}</dd>
              </div>
              <div>
                <dt className="font-semibold">{FULL_LABEL}</dt>
                <dd className="text-pretty">
                  {FULL_HINT} {FULL_WARNING}
                </dd>
              </div>
            </dl>
            <p className={`${TEXT} mt-5`}>{DRAFT_EDIT_LINE}</p>
            <p className={`${TEXT} mt-5`}>{NEVER_LINE}</p>
            <p className={`${TEXT} mt-5`}>{ACCESS_SHEET_NOTE}</p>
            <p className={`${TEXT} mt-5`}>
              You cannot change the level later. To switch, remove the access and connect the app again.{" "}
              {LIFETIME_LINE}
            </p>
          </Section>

          <Section id="try-it">
            <p className={TEXT}>Start with a question, so nothing changes while you check that it works.</p>
            <ol className="mt-5 max-w-prose list-decimal space-y-4 pl-5 text-base leading-relaxed text-ink marker:font-semibold">
              {TRY_IT.map(({ ask, then }) => (
                <li key={ask} className="pl-1">
                  <p className="font-semibold">&ldquo;{ask}&rdquo;</p>
                  <p className="text-graphite text-pretty">{then}</p>
                </li>
              ))}
            </ol>
          </Section>

          <Section id="media">
            <p className={TEXT}>
              An agent brings in your images and video from a public link. The link has to open the file itself, not a
              page that shows it.
            </p>
            <ul className={`${LIST} mt-5`}>
              <li>Images: PNG, JPG or WebP, up to {MCP_LIMITS.imageMb} MB each.</li>
              <li>
                Video: MP4 or MOV, up to {videoMaxLabel()} each. Some platforms take less, and the agent can check
                that before it makes the post.
              </li>
              <li>
                We delete videos 7 days after they are posted everywhere you chose. The agent then sees the video as
                removed and cannot use it in another post, so keep your own copy.
              </li>
              <li>
                A share link from Google Drive or Dropbox usually opens a page, and a link to YouTube, TikTok or
                Instagram always does. Use a link that shows or downloads the file itself.
              </li>
            </ul>
            <p className={`${TEXT} mt-5`}>
              No such link? An app that can reach the files on your computer and send them can upload them itself. Or add
              the file to the Campaign yourself in {BRAND_NAME}, then ask the agent to use it.
            </p>
          </Section>

          <Section id="tools">
            <p className={TEXT}>
              You never type these names. Your AI app picks from them, and it may show you the name when it asks to use
              one. {DRAFT_LABEL} covers all of them except those marked &ldquo;Needs {FULL_LABEL}&rdquo;.
            </p>
            {MCP_TOOL_GROUPS.map((group) => (
              <section key={group.id} aria-labelledby={`tools-${group.id}`} className="mt-10">
                <h3 id={`tools-${group.id}`} className={`${TARGET} ${H3} mb-3`}>
                  {group.title}
                </h3>
                <ul className="border-t border-ink">
                  {group.tools.map((tool) => (
                    <li
                      key={tool.name}
                      className="grid gap-x-8 gap-y-1 border-b border-border py-4 md:grid-cols-[14rem_minmax(0,1fr)]"
                    >
                      <div className="min-w-0">
                        <p className="font-semibold text-ink">{tool.title}</p>
                        <code translate="no" className="font-mono text-sm text-graphite [overflow-wrap:anywhere]">
                          {tool.name}
                        </code>
                      </div>
                      <div className="max-w-prose text-base leading-relaxed text-ink">
                        <p className="text-pretty">{tool.sentence}</p>
                        {tool.level === "full" && <p className="mt-1 text-sm font-semibold">Needs {FULL_LABEL}</p>}
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </Section>

          <Section id="limits">
            <ul className={LIST}>
              <li>What an agent makes counts toward your plan, the same as when you make it.</li>
              <li>
                Each connection can make {MCP_LIMITS.callsPerMinute} calls a minute, and all of them together{" "}
                {MCP_LIMITS.accountCallsPerMinute}. Some tools have a lower limit. One request from you usually takes a
                few calls.
              </li>
              <li>Up to {MCP_LIMITS.openLinkImports} imports from links can be open at a time.</li>
              <li>
                Transcribing a recording uses your plan&apos;s transcription minutes, and a search for clips uses one of
                its suggestion runs. The first few searches that find nothing are given back. A clip is{" "}
                {MCP_LIMITS.clipMinSeconds} to {MCP_LIMITS.clipMaxSeconds} seconds long.
              </li>
              <li>
                An agent cannot open a new recording or export a clip. You do both in {BRAND_NAME}, in Chrome or Edge on
                your computer.
              </li>
              <li>{ACCESS_LIMIT_LINE}</li>
              <li>{RESULTS_LINE}</li>
            </ul>
          </Section>

          <Section id="stop-access">
            <p className={TEXT}>{REMOVE_ACCESS_LINE}</p>
            <ul className={`${LIST} mt-5`}>
              {STOP_LINES.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            <p className={`${TEXT} mt-5`}>{TOKENS_INTRO}</p>
            {SIGN_IN_READY && (
              <p className={`${TEXT} mt-5`}>
                Removing {BRAND_NAME} inside the AI app is not enough. End the access in your {BRAND_NAME} account.
              </p>
            )}
            <p className="mt-3">
              <Link href={AI_AGENTS_HREF} prefetch={false} className={STANDALONE_LINK}>
                Open AI agents in your account
              </Link>
            </p>
          </Section>

          <Section id="problems">
            <dl className="max-w-prose space-y-6 text-base leading-relaxed">
              {PROBLEMS.map(({ see, fix }) => (
                <div key={see}>
                  <dt className="font-semibold text-ink">{see}</dt>
                  <dd className="mt-1 text-graphite text-pretty">{fix}</dd>
                </div>
              ))}
            </dl>
            <p className={`${TEXT} mt-8`}>
              Still stuck? Write to{" "}
              <a href="mailto:support@personnapress.com" className={INLINE_LINK}>
                support@personnapress.com
              </a>{" "}
              and say which app you use and what it shows.
            </p>
          </Section>
        </article>
      </div>
    </>
  );
}
