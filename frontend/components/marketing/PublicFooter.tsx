import Link from "next/link";
import { BrandLogo } from "@/components/brand/BrandMark";
import { MCP_GUIDE_HREF, MCP_PAGE_HREF, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { BRAND_NAME } from "@/lib/brand";
import { CopyrightYear } from "./CopyrightYear";
import { PlatformIcon } from "@/components/ui/PlatformIcon";

export function PublicFooter() {
  return (
    <footer className="border-t border-border">
      <div className="max-w-6xl mx-auto px-6 py-10">
        <div className="flex flex-col md:flex-row gap-10 md:gap-16">

          {/* Logo */}
          <div className="shrink-0">
            <Link
              href="/"
              aria-label={`${BRAND_NAME} home`}
              className="inline-flex focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            >
              <BrandLogo markClassName="size-6" wordmarkClassName="text-lg" />
            </Link>
          </div>

          {/* Nav columns — 2-up grid on mobile, flex-wrap from sm */}
          <nav
            aria-label="Footer navigation"
            className="grid grid-cols-2 gap-8 sm:flex sm:flex-wrap sm:gap-10 md:gap-16 flex-1"
          >

            {/* Company */}
            <div className="flex flex-col gap-3">
              <p className="font-mono text-[10px] uppercase tracking-widest text-graphite">Company</p>
              <Link href="/about" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">About</Link>
            </div>

            {/* Product */}
            <div className="flex flex-col gap-3">
              <p className="font-mono text-[10px] uppercase tracking-widest text-graphite">Product</p>
              <Link href="/#how-it-works" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">How it works</Link>
              <Link href="/#platforms" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Platforms</Link>
              <Link href="/#pricing" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Pricing</Link>
              <Link href="/brand-voice-generator" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Brand Voice Generator</Link>
              <Link href="/ai-video-clip-maker" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">AI Video Clip Maker</Link>
              <Link href="/social-media-content-planner" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Social Media Content Planner</Link>
              <Link href="/github-publisher" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">GitHub Publisher</Link>
              <Link href="/headless-blog-api" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Headless Blog API</Link>
              <Link href="/headless-blog-api/docs" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">API Docs</Link>
              {aiAgentsEnabled() && (
                <>
                  <Link href={MCP_PAGE_HREF} className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">MCP Server</Link>
                  <Link href={MCP_GUIDE_HREF} className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">MCP Setup Guide</Link>
                </>
              )}
              <Link href="/#faq" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">FAQ</Link>
            </div>

            {/* Resources */}
            <div className="flex flex-col gap-3">
              <p className="font-mono text-[10px] uppercase tracking-widest text-graphite">Resources</p>
              <Link href="/blog" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Blog</Link>
              <Link
                href="/blog/how-to-use-ai-to-write-blog-posts"
                className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1"
              >
                How to use AI to write blog posts
              </Link>
              <Link href="/best-ai-blog-writers" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Best AI blog writers</Link>
              <Link href="/jasper-alternatives" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Jasper alternatives</Link>
              <Link href="/copy-ai-alternatives" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Copy.ai alternatives</Link>
              <Link href="/writesonic-alternatives" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Writesonic alternatives</Link>
            </div>

            {/* Use cases */}
            <div className="flex flex-col gap-3">
              <p className="font-mono text-[10px] uppercase tracking-widest text-graphite">Use cases</p>
              <Link href="/ai-blog-writer-for-saas-founders" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">For SaaS founders</Link>
              <Link href="/ai-content-for-coaches" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">For coaches</Link>
              <Link href="/white-label-content-for-agencies" className="font-mono text-xs text-graphite hover:text-ink transition-colors leading-snug focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">For agencies</Link>
            </div>

            {/* Account */}
            <div className="flex flex-col gap-3">
              <p className="font-mono text-[10px] uppercase tracking-widest text-graphite">Account</p>
              <Link href="/register" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Sign up</Link>
              <Link href="/login" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Log in</Link>
            </div>

          </nav>
        </div>

        {/* Bottom bar */}
        <div className="border-t border-border mt-8 pt-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
          <p className="font-mono text-xs text-graphite">
            &copy; <CopyrightYear /> PersonPress. All rights reserved.
          </p>
          <div className="flex flex-row items-center justify-between sm:contents gap-4">
            <nav aria-label="PersonPress social links" className="flex items-center gap-4">
              <a
                href="https://www.facebook.com/personnapress/"
                target="_blank"
                rel="noopener noreferrer"
                aria-label="PersonPress on Facebook"
                className="text-graphite hover:opacity-70 transition-opacity duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                <PlatformIcon platform="facebook_page" className="size-5" color="brand" aria-hidden="true" />
              </a>
            </nav>
            <nav className="flex items-center gap-4" aria-label="Legal">
              <Link href="/terms" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Terms of Service</Link>
              <span className="font-mono text-xs text-graphite/40" aria-hidden="true">&middot;</span>
              <Link href="/privacy" className="font-mono text-xs text-graphite hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1">Privacy Policy</Link>
            </nav>
          </div>
        </div>
      </div>
    </footer>
  );
}
