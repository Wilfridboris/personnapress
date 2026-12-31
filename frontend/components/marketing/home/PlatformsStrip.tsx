import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { SectionHeader } from "./ui";

const PLATFORMS = [
  { platform: "wordpress", label: "WordPress", formats: "Self-hosted and WordPress.com blog posts" },
  { platform: "webflow", label: "Webflow", formats: "Blog posts" },
  { platform: "github_pages", label: "GitHub Pages", formats: "Blog posts" },
  { platform: "headless", label: "Headless blog API", formats: "Your posts for any website or app" },
  { platform: "linkedin", label: "LinkedIn", formats: "Profile or company page: posts, images, polls, document carousels, video" },
  { platform: "x", label: "X", formats: "Posts, threads, polls, images, video" },
  { platform: "instagram", label: "Instagram", formats: "Feed, carousel, Story, Reel" },
  { platform: "facebook_page", label: "Facebook Page", formats: "Feed, Story, Reel" },
  { platform: "threads", label: "Threads", formats: "Posts, carousels, video" },
  { platform: "youtube", label: "YouTube", formats: "Shorts" },
];

export function PlatformsStrip() {
  return (
    <section aria-labelledby="platforms-heading" id="platforms" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader
        id="platforms-heading"
        eyebrow="Platforms"
        title="Publishes where your readers already are"
        intro="Connect your blog and your social accounts once. Every approved piece goes out in the format each platform expects."
      />
      <ul className="grid grid-cols-1 sm:grid-cols-2 gap-px border border-border bg-border">
        {PLATFORMS.map(({ platform, label, formats }) => (
          <li key={platform} className="bg-paper p-6 flex items-start gap-4">
            <PlatformIcon platform={platform} className="size-5 shrink-0 mt-0.5 text-ink" color="mono" />
            <div>
              <p className="font-medium text-ink">{label}</p>
              <p className="text-sm text-graphite leading-relaxed text-pretty mt-1">{formats}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
