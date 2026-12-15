import type { Metadata } from "next";
import { notFound } from "next/navigation";
import Link from "next/link";
import Image from "next/image";
import { ArrowLeft } from "lucide-react";
import {
  BRAND_LOGO_IMAGE,
  BRAND_LOGO_IMAGE_SIZE,
  BRAND_NAME,
  BRAND_OG_IMAGE,
  BRAND_OG_IMAGE_HEIGHT,
  BRAND_OG_IMAGE_WIDTH,
  LEGACY_BRAND_NAME,
} from "@/lib/brand";
import { EmailCaptureWidget } from "@/components/marketing/EmailCaptureWidget";

export const revalidate = 3600;
export const dynamicParams = true;

const API_BASE = "https://api.personpress.com";
const SITE_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");

interface ArticleSeo {
  reading_time_minutes: number;
  meta_description?: string | null;
  og?: { title?: string; description?: string; image?: string } | null;
  json_ld?: Record<string, unknown> | null;
}

interface ArticleDetail {
  slug: string;
  title: string;
  excerpt: string;
  featured_image_url: string | null;
  featured_image_alt: string | null;
  author: string;
  tags: string[];
  category: string | null;
  published_at: string;
  updated_at: string;
  reading_time_minutes: number;
  html: string;
  seo: ArticleSeo;
}

async function fetchArticle(slug: string): Promise<ArticleDetail | null> {
  const token = process.env.PERSONNAPRESS_DELIVERY_TOKEN;
  if (!token) return null;
  try {
    const res = await fetch(
      `${API_BASE}/public/v1/articles/${encodeURIComponent(slug)}`,
      {
        headers: { Authorization: `Bearer ${token}` },
        next: { revalidate: 3600 },
      }
    );
    if (!res.ok) return null;
    const data = await res.json();
    if (!data?.slug || !data?.html) return null;
    return data as ArticleDetail;
  } catch {
    return null;
  }
}

export async function generateStaticParams(): Promise<{ slug: string }[]> {
  const slugs: { slug: string }[] = [];
  try {
    const token = process.env.PERSONNAPRESS_DELIVERY_TOKEN;
    if (!token) return slugs;
    const PAGE_SIZE = 100;
    const MAX_PAGES = 100; // safety bound: caps prebuild at 10k articles
    for (let page = 1; page <= MAX_PAGES; page++) {
      const res = await fetch(
        `${API_BASE}/public/v1/articles?page=${page}&page_size=${PAGE_SIZE}`,
        {
          headers: { Authorization: `Bearer ${token}` },
          next: { revalidate: 3600 },
        }
      );
      if (!res.ok) break;
      const data = await res.json();
      const items: { slug: string }[] = data.data ?? [];
      for (const a of items) slugs.push({ slug: a.slug });
      if (items.length < PAGE_SIZE) break; // last page reached
    }
    return slugs;
  } catch {
    return slugs;
  }
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const article = await fetchArticle(slug);
  if (!article) notFound();

  const title = article.title;
  const description = article.seo?.meta_description ?? article.excerpt ?? "";
  const ogTitle = article.seo?.og?.title ?? article.title;
  const ogDescription = article.seo?.og?.description ?? article.excerpt ?? "";
  const ogImageUrl = article.seo?.og?.image ?? article.featured_image_url;

  const metadata: Metadata = {
    title,
    description,
    alternates: { canonical: `/blog/${article.slug}` },
    openGraph: {
      title: ogTitle,
      description: ogDescription,
      url: `/blog/${article.slug}`,
      type: "article",
      images: [
        ogImageUrl
          ? { url: ogImageUrl, width: 1200, height: 630, alt: ogTitle }
          : { url: BRAND_OG_IMAGE, width: BRAND_OG_IMAGE_WIDTH, height: BRAND_OG_IMAGE_HEIGHT, alt: BRAND_NAME },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title: ogTitle,
      description: ogDescription,
      images: [ogImageUrl ?? `${SITE_URL}${BRAND_OG_IMAGE}`],
    },
  };

  return metadata;
}

function formatDate(iso: string): string {
  try {
    return new Intl.DateTimeFormat("en-US", {
      year: "numeric",
      month: "long",
      day: "numeric",
    }).format(new Date(iso));
  } catch {
    return "";
  }
}

export default async function BlogDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const article = await fetchArticle(slug);
  if (!article) notFound();

  const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");
  const articleAuthor = article.author || "Boris Kwayep";
  const schemaBlogPosting = article.seo?.json_ld ?? {
    "@context": "https://schema.org",
    "@type": "BlogPosting",
    headline: article.title,
    description: article.excerpt,
    url: `${APP_URL}/blog/${article.slug}`,
    datePublished: article.published_at,
    dateModified: article.updated_at,
    author: {
      "@type": "Person",
      name: articleAuthor,
      url: APP_URL,
    },
    publisher: {
      "@type": "Organization",
      name: BRAND_NAME,
      alternateName: LEGACY_BRAND_NAME,
      url: APP_URL,
      logo: {
        "@type": "ImageObject",
        url: `${APP_URL}${BRAND_LOGO_IMAGE}`,
        width: BRAND_LOGO_IMAGE_SIZE,
        height: BRAND_LOGO_IMAGE_SIZE,
      },
    },
    ...(article.featured_image_url
      ? { image: { "@type": "ImageObject", url: article.featured_image_url } }
      : {}),
  };

  return (
    <main className="min-h-screen bg-paper">
      {/* JSON-LD structured data */}
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(schemaBlogPosting).replace(/</g, "\\u003c") }}
      />

      {/* Back nav */}
      <div className="max-w-3xl mx-auto px-6 pt-12">
        <Link
          href="/blog"
          className="inline-flex items-center gap-2 text-sm text-graphite hover:text-ink transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-sm"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          Blog
        </Link>
      </div>

      {/* Article header */}
      <header className="max-w-3xl mx-auto px-6 pt-8 pb-10">
        <p className="font-mono text-xs text-graphite uppercase tracking-widest mb-4">
          {article.category ?? article.tags?.[0] ?? "Article"}
        </p>
        <h1 className="font-display text-4xl md:text-5xl font-bold text-ink text-balance leading-tight">
          {article.title}
        </h1>
        <div className="flex items-center gap-3 font-mono text-xs text-graphite mt-6 flex-wrap">
          <span>{articleAuthor}</span>
          <span aria-hidden="true">&middot;</span>
          <time dateTime={article.published_at}>{formatDate(article.published_at)}</time>
          <span aria-hidden="true">&middot;</span>
          <span>{article.reading_time_minutes} min read</span>
        </div>
        {!article.author && (
          <p className="text-sm text-graphite mt-3 max-w-xl">
            Boris Kwayep is the founder of PersonPress, building tools that help founders and marketers publish content that sounds like them.
          </p>
        )}
      </header>

      {/* Featured image */}
      {article.featured_image_url && (
        <div className="max-w-4xl mx-auto px-6 mb-12">
          <div className="border border-border overflow-hidden relative aspect-video">
            <Image
              src={article.featured_image_url}
              alt={article.featured_image_alt || article.title}
              fill
              style={{ objectFit: "cover" }}
              priority
              sizes="(max-width: 1024px) 100vw, 896px"
            />
          </div>
        </div>
      )}

      {/* Article body */}
      <div className="max-w-3xl mx-auto px-6 pb-16">
        {/* HTML sanitized by public API _strip_scripts(); safe to render as-is.
            H1 tags are demoted to H2 to preserve single-H1 invariant. */}
        <div
          className="prose prose-sm md:prose-base max-w-none font-sans text-ink
            prose-headings:font-display prose-headings:text-ink prose-headings:font-bold
            prose-a:text-ink prose-a:underline prose-a:underline-offset-2
            prose-img:border prose-img:border-border prose-img:rounded-none
            prose-blockquote:border-l-ink prose-blockquote:text-graphite
            prose-code:bg-highlighter prose-code:text-ink prose-code:px-1 prose-code:rounded-none
            max-md:prose-table:block max-md:prose-table:overflow-x-auto max-md:break-words"
          dangerouslySetInnerHTML={{
            __html: article.html
              .replace(/<h1(\s|>)/gi, "<h2$1")
              .replace(/<\/h1>/gi, "</h2>"),
          }}
        />
      </div>

      <EmailCaptureWidget source="blog" />

      {/* Bottom nav */}
      <div className="max-w-3xl mx-auto px-6 pb-24 border-t border-border pt-8 mt-4">
        <Link
          href="/blog"
          className="inline-flex items-center gap-2 text-sm text-graphite hover:text-ink transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 rounded-sm"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          Back to Blog
        </Link>
      </div>
    </main>
  );
}
