import type { ReactNode } from "react";
import Link from "next/link";
import { FOCUS_RING, SIGN_UP_HREF } from "@/components/marketing/home/ui";
import { MCP_GUIDE_HREF } from "@/lib/aiAgentsSwitch";
import { withLoginReturn } from "@/lib/loginReturn";

/** A link that stands alone: a 44px target. */
export const STANDALONE_LINK = `inline-flex min-h-11 items-center text-ink underline underline-offset-4 hover:text-graphite transition-colors ${FOCUS_RING}`;
/** A link inside a sentence. */
export const INLINE_LINK = `text-ink underline underline-offset-2 hover:text-graphite transition-colors ${FOCUS_RING}`;

/**
 * Sign-up for a new visitor. `proxy.ts` sends someone who is signed in to
 * the AI agents page instead, so the page itself stays static. A plain link,
 * not `Link`: the router would reuse the answer it prefetched for the header's
 * `/register`, which leads to the Dashboard.
 */
export function connectHref(): string {
  return withLoginReturn(SIGN_UP_HREF, "ai-agents");
}

export function ConnectCta() {
  return (
    <a
      href={connectHref()}
      className={`inline-flex min-h-11 items-center justify-center bg-ink px-8 py-4 font-medium text-paper shadow-brutal transition-all hover:translate-x-1 hover:translate-y-1 hover:shadow-none max-sm:w-full ${FOCUS_RING}`}
    >
      Connect your AI app
    </a>
  );
}

export function GuideLink({ hash = "", children }: { hash?: string; children: ReactNode }) {
  return (
    <Link href={`${MCP_GUIDE_HREF}${hash}`} className={STANDALONE_LINK}>
      {children}
    </Link>
  );
}

/** The device of these pages: where an agent stops, drawn across a sheet of work. */
export function StopLine({ children }: { children: ReactNode }) {
  return (
    <p className="border-t-4 border-ink bg-highlighter px-5 py-3 font-body text-base font-semibold text-ink sm:px-8">
      {children}
    </p>
  );
}

export function JsonLd({ data }: { data: object }) {
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{ __html: JSON.stringify(data).replace(/</g, "\\u003c") }}
    />
  );
}
