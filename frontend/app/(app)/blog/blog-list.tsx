"use client";

import Link from "next/link";
import { Newspaper, Plus } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { articlesApi } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonGroup, SkeletonRow } from "@/components/ui/Skeleton";
import type { ArticleListItem } from "@/lib/types";

/** The notes page with "Article and posts" chosen. */
const NEW_ARTICLE_HREF = "/campaigns/new?type=blog_full";

// ── article row ──────────────────────────────────────────────────────────────
function ArticleRow({ article }: { article: ArticleListItem }) {
  const pubDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" }).format(
    new Date(article.published_at),
  );
  const updatedDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" }).format(
    new Date(article.updated_at),
  );

  return (
    <Link
      href={`/articles/${article.id}`}
      className="flex items-center gap-4 px-6 py-4 border-b border-border min-h-[44px] hover:bg-highlighter/30 transition-colors duration-200 focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 focus-visible:outline-none"
    >
      <span className="flex-1 font-display font-semibold text-ink text-sm leading-snug truncate">
        {article.title}
      </span>
      <span className="font-mono text-[13px] text-graphite hidden sm:block truncate max-w-[180px]">
        {article.slug}
      </span>
      <StatusBadge domain="article" status={article.status} />
      <span className="font-mono text-[12px] text-graphite hidden md:block whitespace-nowrap">
        {pubDate}
      </span>
      <span className="font-mono text-[12px] text-graphite hidden lg:block whitespace-nowrap">
        Updated {updatedDate}
      </span>
    </Link>
  );
}

// ── main component ────────────────────────────────────────────────────────────
export function BlogList() {
  const { activeClientId, isInitialized } = useClientStore();

  const { data, isLoading, isError } = useQuery({
    queryKey: ["articles", activeClientId],
    queryFn: () => articlesApi.list(activeClientId!),
    enabled: !!activeClientId && isInitialized,
    staleTime: 30_000,
  });

  const noClient = isInitialized && !activeClientId;
  const isEmpty =
    isInitialized && !!activeClientId && !isLoading && !isError && data?.items.length === 0;
  // One primary per place: the header action shows only beside a loaded list
  // with articles. The empty and no-client states carry their own action.
  const hasArticles =
    isInitialized && !!activeClientId && !isLoading && !isError && (data?.items.length ?? 0) > 0;

  return (
    <div>
      <PageHeader
        title="Article Manager"
        subtitle="Edit and manage your published articles."
        actions={
          hasArticles ? (
            <Button href={NEW_ARTICLE_HREF} iconStart={Plus}>
              New article
            </Button>
          ) : undefined
        }
      />

      {noClient ? (
        <EmptyState
          title="No client selected."
          body="Choose a client in the sidebar or create one."
          action={{ href: "/clients/new", children: "New client" }}
        />
      ) : isEmpty ? (
        <EmptyState
          icon={Newspaper}
          title="No articles yet."
          body="Articles come from Campaigns with a blog part."
          action={{ href: NEW_ARTICLE_HREF, children: "New article" }}
        />
      ) : (
      <div className="border border-ink">
        {/* Column headers */}
        <div className="flex items-center gap-4 px-6 py-2 border-b border-border bg-paper">
          <span className="flex-1 text-[11px] font-medium uppercase tracking-[0.06em] text-graphite">Title</span>
          <span className="font-mono text-[11px] font-medium uppercase tracking-[0.06em] text-graphite hidden sm:block w-[180px]">Slug</span>
          <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-graphite w-[80px]">Status</span>
          <span className="font-mono text-[11px] font-medium uppercase tracking-[0.06em] text-graphite hidden md:block w-[100px]">Published</span>
          <span className="font-mono text-[11px] font-medium uppercase tracking-[0.06em] text-graphite hidden lg:block w-[120px]">Updated</span>
        </div>

        {/* Loading */}
        {(isLoading || !isInitialized) && (
          <SkeletonGroup label="Blog">
            <SkeletonRow thumbnail={false} />
            <SkeletonRow thumbnail={false} />
            <SkeletonRow thumbnail={false} />
          </SkeletonGroup>
        )}

        {/* Error */}
        {isError && !isLoading && (
          <p className="px-6 py-8 text-sm text-danger">
            Failed to load articles. Please refresh.
          </p>
        )}

        {/* Articles */}
        {data?.items.map((article) => (
          <ArticleRow key={article.id} article={article} />
        ))}
      </div>
      )}
    </div>
  );
}
