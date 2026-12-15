import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { TRIAL_DAYS } from "@/components/marketing/plans.data";

export const FOCUS_RING =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2";

/** Where every sign-up CTA on the homepage goes. */
export const SIGN_UP_HREF = "/register";

export const PRIMARY_CTA_LABEL = `Start free for ${TRIAL_DAYS} days`;

export function PrimaryCta({ label = PRIMARY_CTA_LABEL, className = "" }: { label?: string; className?: string }) {
  return (
    <Link
      href={SIGN_UP_HREF}
      className={`inline-flex min-h-11 items-center justify-center gap-2 bg-ink text-paper font-medium px-8 py-4 shadow-brutal hover:shadow-none hover:translate-x-1 hover:translate-y-1 transition-all ${FOCUS_RING} ${className}`}
    >
      {label}
      <ArrowRight className="size-4" aria-hidden="true" />
    </Link>
  );
}

/** Eyebrow plus a Playfair h2, linked to its section by id. */
export function SectionHeader({
  id,
  eyebrow,
  title,
  intro,
}: {
  id: string;
  eyebrow: string;
  title: string;
  intro?: string;
}) {
  return (
    <header className="mb-12 max-w-3xl">
      <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">{eyebrow}</p>
      <h2 id={id} className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance leading-tight">
        {title}
      </h2>
      {intro ? <p className="mt-5 text-lg text-graphite leading-relaxed text-pretty">{intro}</p> : null}
    </header>
  );
}

export function Divider() {
  return <div className="border-t border-border" />;
}
