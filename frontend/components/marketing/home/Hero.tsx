import { BRAND_TAGLINE } from "@/lib/brand";
import { HeroDemo } from "./HeroDemo";
import { FOCUS_RING, PrimaryCta } from "./ui";

export const HERO_POSTER_SRC = "/images/landing/dashboard-overview.png";
export const HERO_POSTER_WIDTH = 1637;
export const HERO_POSTER_HEIGHT = 823;
export const HERO_POSTER_ALT =
  "PersonPress dashboard with a content campaign in progress, its brand voice settings and the connected publishing platforms";

export function Hero() {
  return (
    <section aria-labelledby="hero-heading" className="max-w-6xl mx-auto px-6 pt-10 md:pt-20 pb-16 md:pb-20">
      <div className="max-w-3xl">
        <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-5">{BRAND_TAGLINE}</p>
        <h1
          id="hero-heading"
          className="font-display text-4xl sm:text-5xl lg:text-6xl font-bold text-ink leading-tight tracking-tight text-balance mb-6"
        >
          The AI content creator{" "}
          <span className="relative">
            that writes in your voice.
            <span className="absolute -bottom-1 left-0 w-full h-0.5 bg-highlighter" aria-hidden="true" />
          </span>
        </h1>
        <p className="text-lg md:text-xl text-graphite leading-relaxed text-pretty mb-8 max-w-2xl">
          One idea or one recording becomes a blog post, posts for LinkedIn, X, Instagram, Facebook and Threads,
          and short video clips. You approve everything before it goes live.
        </p>
        <div className="flex items-center gap-x-6 gap-y-4 flex-wrap">
          <PrimaryCta />
          <a
            href="#how-it-works"
            className={`inline-flex min-h-11 items-center text-sm text-graphite underline underline-offset-4 hover:text-ink transition-colors ${FOCUS_RING}`}
          >
            See how it works
          </a>
        </div>
        <p className="font-mono text-xs text-graphite mt-4">No card required</p>
      </div>

      <div className="mt-12 md:mt-16">
        <HeroDemo
          posterSrc={HERO_POSTER_SRC}
          posterAlt={HERO_POSTER_ALT}
          posterWidth={HERO_POSTER_WIDTH}
          posterHeight={HERO_POSTER_HEIGHT}
        />
      </div>
    </section>
  );
}
