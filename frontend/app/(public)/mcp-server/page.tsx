import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { FaqAccordion } from "@/app/_components/FaqAccordion";
import { Divider } from "@/components/marketing/home/ui";
import {
  APP_PLANS_LINE,
  MCP_DESCRIPTION,
  MCP_FAQ,
  MCP_H1,
  MCP_LEDE,
  MCP_TITLE,
  ONE_REQUEST,
  REMOVE_ACCESS_LINE,
  REQUESTS,
  STOP_LINES,
  appNeeds,
  needsFullAccess,
} from "@/components/marketing/mcp/mcp.data";
import { APP_URL, PRODUCT_JSON_LD, breadcrumbJsonLd, mcpPageMetadata } from "@/components/marketing/mcp/metadata";
import { ConnectCta, GuideLink, JsonLd, StopLine } from "@/components/marketing/mcp/ui";
import { TRIAL_DAYS } from "@/components/marketing/plans.data";
import { InlineAlert } from "@/components/ui/InlineAlert";
import {
  ACCESS_SHEET,
  ACCESS_SHEET_NOTE,
  DRAFT_LABEL,
  FULL_LABEL,
  FULL_WARNING,
  accessLevelLabel,
} from "@/lib/aiAgents";
import { MCP_PAGE_HREF, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { AI_APPS, appSteps, notYetLine } from "@/lib/aiApps";
import { BRAND_NAME } from "@/lib/brand";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  if (!aiAgentsEnabled()) return {};
  return mcpPageMetadata(MCP_PAGE_HREF, MCP_TITLE, MCP_DESCRIPTION);
}

// A page about the product, not a second product: the homepage has its offers.
const jsonLdWebPage = {
  "@context": "https://schema.org",
  "@type": "WebPage",
  name: MCP_H1,
  description: MCP_DESCRIPTION,
  url: `${APP_URL}${MCP_PAGE_HREF}`,
  about: PRODUCT_JSON_LD,
};

const jsonLdFaq = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: MCP_FAQ.map(({ question, answer }) => ({
    "@type": "Question",
    name: question,
    acceptedAnswer: { "@type": "Answer", text: answer },
  })),
};

const H2 = "font-display text-3xl sm:text-4xl font-bold text-ink text-balance leading-tight";
const SECTION = "max-w-6xl mx-auto px-6 py-16 md:py-20";

export default function McpServerPage() {
  if (!aiAgentsEnabled()) notFound();

  return (
    <>
      <JsonLd data={jsonLdWebPage} />
      <JsonLd data={breadcrumbJsonLd([["MCP server", MCP_PAGE_HREF]])} />
      <JsonLd data={jsonLdFaq} />

      <div className="-mt-8 -mx-4">
        <section className="max-w-6xl mx-auto px-6 pt-12 md:pt-20 pb-16 md:pb-20 grid gap-12 lg:grid-cols-[minmax(0,11fr)_minmax(0,10fr)] lg:gap-16 lg:items-start">
          <div>
            <h1 className="font-display text-4xl sm:text-5xl font-bold text-ink leading-[1.1] tracking-tight text-balance break-words mb-6">
              {MCP_H1}
            </h1>
            <p className="text-lg md:text-xl text-graphite leading-relaxed text-pretty mb-8 max-w-prose">{MCP_LEDE}</p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
              <ConnectCta />
              <GuideLink>Read the setup guide</GuideLink>
            </div>
            <p className="text-sm text-graphite mt-5">
              New here? You start with a {TRIAL_DAYS}-day free trial. No credit card required.
            </p>
            <p className="text-sm text-graphite mt-1">{APP_PLANS_LINE}</p>
          </div>

          <div role="group" aria-labelledby="one-request-heading" className="border border-ink bg-paper-deep">
            <div className="px-5 pt-6 pb-6 sm:px-8 sm:pt-8">
              <h2 id="one-request-heading" className="font-body text-base font-semibold text-ink mb-4">
                One request, start to finish
              </h2>
              <p className="text-sm text-graphite mb-1">You type this in your AI app:</p>
              <blockquote className="font-display text-2xl font-bold leading-snug text-ink text-balance mb-6">
                &ldquo;{ONE_REQUEST.ask}&rdquo;
              </blockquote>
              <p className="text-sm text-graphite mb-2">The agent does this:</p>
              <ol className="list-decimal space-y-2 pl-5 text-base leading-relaxed text-ink marker:font-semibold">
                {ONE_REQUEST.agent.map((step) => (
                  <li key={step} className="pl-1">
                    {step}
                  </li>
                ))}
              </ol>
            </div>
            <StopLine>{DRAFT_LABEL} stops here</StopLine>
            <p className="px-5 py-6 text-base leading-relaxed text-ink text-pretty sm:px-8">{ONE_REQUEST.you}</p>
          </div>
        </section>

        <Divider />

        <section aria-labelledby="requests-heading" className={SECTION}>
          <h2 id="requests-heading" className={`${H2} mb-10`}>
            What you can ask for
          </h2>
          <ul className="border-t border-ink">
            {REQUESTS.map(({ ask, result, tools }) => {
              const full = needsFullAccess(tools);
              return (
                <li
                  key={ask}
                  className="grid gap-x-10 gap-y-3 border-b border-border py-6 md:grid-cols-[minmax(0,5fr)_minmax(0,5fr)_9rem]"
                >
                  <p className="font-display text-xl font-bold leading-snug text-ink text-pretty">&ldquo;{ask}&rdquo;</p>
                  <p className="text-base leading-relaxed text-graphite text-pretty">{result}</p>
                  <p className="text-sm font-semibold leading-relaxed text-ink md:text-right">
                    {full ? `Needs ${FULL_LABEL}` : DRAFT_LABEL}
                  </p>
                </li>
              );
            })}
          </ul>
          <p className="mt-4">
            <GuideLink hash="#tools">See everything an agent can do</GuideLink>
          </p>
        </section>

        <Divider />

        <section aria-labelledby="levels-heading" className={SECTION}>
          <h2 id="levels-heading" className={`${H2} mb-5`}>
            Where an agent stops
          </h2>
          <p className="text-lg text-graphite leading-relaxed text-pretty max-w-prose mb-10">
            You choose one of two levels when you connect an app. {DRAFT_LABEL} is selected unless you change it.
          </p>
          <div className="border border-ink bg-paper-deep">
            {ACCESS_SHEET.map((group) => (
              <div key={group.title}>
                <div className="grid gap-x-10 gap-y-3 px-5 py-6 sm:px-8 sm:py-8 md:grid-cols-[14rem_minmax(0,1fr)]">
                  <h3 className="font-display text-xl font-bold text-ink">{group.title}</h3>
                  <ul className="list-disc space-y-1.5 pl-5 text-base leading-relaxed text-ink marker:text-graphite">
                    {group.items.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </div>
                {group.level && <StopLine>{accessLevelLabel(group.level)} stops here</StopLine>}
              </div>
            ))}
          </div>
          <InlineAlert
            tone="info"
            title={`An agent with ${FULL_LABEL} can publish without you checking first`}
            className="mt-6 max-w-3xl"
          >
            {FULL_WARNING}
          </InlineAlert>
          <p className="mt-4 max-w-3xl text-sm leading-relaxed text-graphite text-pretty">{ACCESS_SHEET_NOTE}</p>
        </section>

        <Divider />

        <section aria-labelledby="apps-heading" className={SECTION}>
          <h2 id="apps-heading" className={`${H2} mb-10`}>
            Which AI apps work
          </h2>
          <ul className="border-t border-ink">
            {AI_APPS.map((app) => (
              <li
                key={app.id}
                className="grid gap-x-10 gap-y-1 border-b border-border py-5 md:grid-cols-[14rem_minmax(0,1fr)_auto] md:items-baseline"
              >
                <h3 className="font-display text-xl font-bold text-ink">{app.label}</h3>
                <p className="text-base leading-relaxed text-graphite text-pretty max-w-prose">
                  {[appNeeds(app), notYetLine([app])].filter(Boolean).join(" ")}
                </p>
                {appSteps(app) && (
                  <GuideLink hash={`#${app.id}`}>
                    See the steps <span className="sr-only">for {app.label}</span>
                  </GuideLink>
                )}
              </li>
            ))}
          </ul>
        </section>

        <Divider />

        <section aria-labelledby="stop-heading" className={SECTION}>
          <h2 id="stop-heading" className={`${H2} mb-5`}>
            Stop it any time
          </h2>
          <div className="max-w-prose space-y-4 text-lg leading-relaxed text-graphite text-pretty">
            <p>{REMOVE_ACCESS_LINE}</p>
            {STOP_LINES.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </div>
        </section>

        <Divider />

        <section aria-labelledby="faq-heading" className={SECTION}>
          <h2 id="faq-heading" className={`${H2} mb-10`}>
            Questions about AI agents in {BRAND_NAME}
          </h2>
          <FaqAccordion items={[...MCP_FAQ]} />
        </section>

        <Divider />

        <section aria-labelledby="start-heading" className={SECTION}>
          <div className="border border-ink p-6 sm:p-12 shadow-brutal">
            <h2 id="start-heading" className={`${H2} mb-4`}>
              Start with one request
            </h2>
            <p className="text-lg text-graphite leading-relaxed text-pretty max-w-prose mb-8">
              Connect an AI app you use, keep it on {DRAFT_LABEL}, and ask for next week&apos;s posts. You read them
              before they go anywhere.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
              <ConnectCta />
              <GuideLink>Read the setup guide</GuideLink>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
