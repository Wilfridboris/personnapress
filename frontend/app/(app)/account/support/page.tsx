import type { Metadata } from "next";
import { Mail, ArrowUpRight } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";

export const metadata: Metadata = {
  title: "Help",
  robots: { index: false },
};

const QUICK_ACTIONS = [
  { label: "Request beta access", subject: "Beta access request, PersonnaPress" },
  { label: "Report a bug", subject: "Bug report, PersonnaPress" },
  { label: "Feature request", subject: "Feature request, PersonnaPress" },
  { label: "Billing question", subject: "Billing question, PersonnaPress" },
] as const;

export default function SupportPage() {
  return (
    <div className="max-w-lg">
      <PageHeader title="Help" className="mb-0" />

      <hr className="border-border my-6" />

      <section aria-labelledby="help-contact">
        {/* Real headings under the H1, so the two parts are in the page outline (1.3.1). */}
        <h2 id="help-contact" className="font-body text-label text-graphite mb-2">
          Contact
        </h2>
        <a
          href="mailto:support@personnapress.com"
          className="font-body text-sm text-ink underline underline-offset-2 hover:text-graphite transition-colors"
        >
          support@personnapress.com
        </a>
        <p className="font-body text-xs text-graphite mt-1">
          We typically respond within 24 hours on business days.
        </p>
      </section>

      <hr className="border-border my-6" />

      <section aria-labelledby="help-requests">
        <h2 id="help-requests" className="font-body text-label text-graphite mb-3">
          Quick requests
        </h2>
        <p className="font-body text-sm text-graphite mb-4">
          Opens a pre-filled email for common requests.
        </p>
        <div className="space-y-2">
          {QUICK_ACTIONS.map(({ label, subject }) => (
            <a
              key={subject}
              href={`mailto:support@personnapress.com?subject=${encodeURIComponent(subject)}`}
              className="flex items-center gap-3 w-full px-4 min-h-[44px] border border-border bg-white text-ink text-sm hover:bg-paper transition-colors"
            >
              <Mail className="size-4 shrink-0 text-graphite" aria-hidden="true" />
              <span className="flex-1">{label}</span>
              <ArrowUpRight className="size-3.5 shrink-0 text-graphite" aria-hidden="true" />
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}
