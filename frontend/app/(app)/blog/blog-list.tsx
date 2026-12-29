"use client";

import { useEffect, useId, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { BookOpen, ExternalLink, Plus } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { articlesApi } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Button } from "@/components/ui/Button";
import { Card, CardLink } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { SkeletonGroup, SkeletonRow } from "@/components/ui/Skeleton";
import { articleDisplayStatus } from "@/lib/status";
import type { ArticleListItem } from "@/lib/types";
import {
  ARTICLES_PER_PAGE,
  SEARCH_DEBOUNCE_MS,
  articleDateLine,
  articleLiveUrl,
  articleListHref,
  readArticleListParams,
} from "./articleList";

/** Write it yourself, or have it written: the choice is made there. */
const NEW_ARTICLE_HREF = "/articles/new";

// ── article row ──────────────────────────────────────────────────────────────
function ArticleRow({ article }: { article: ArticleListItem }) {
  const date = articleDateLine(article);
  const liveUrl = articleLiveUrl(article);

  return (
    <Card as="li" interactive padding="sm" className="flex min-w-0 items-center gap-4">
      <MediaThumb
        kind="image"
        size="sm"
        src={article.featured_image_url}
        alt={article.featured_image_alt}
        index={1}
        total={1}
        labelled
      />
      <div className="min-w-0 flex-1">
        <h2 className="font-display text-base font-semibold leading-snug text-ink break-words [overflow-wrap:anywhere]">
          <CardLink href={`/articles/${article.id}`}>{article.title}</CardLink>
        </h2>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
          <StatusBadge domain="article" status={articleDisplayStatus(article).key} />
          {date && (
            <span className="text-xs text-graphite">
              {date.label} <time dateTime={date.iso}>{date.text}</time>
            </span>
          )}
          {date?.note && <span className="text-xs font-medium text-ink">{date.note}</span>}
        </div>
      </div>
      {liveUrl && (
        <a
          href={liveUrl}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`View live: ${article.title}, opens in a new tab`}
          className="relative z-10 inline-flex min-h-11 shrink-0 items-center gap-1.5 text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite"
        >
          View live
          <ExternalLink className="size-3.5" aria-hidden="true" />
        </a>
      )}
    </Card>
  );
}

// ── main component ────────────────────────────────────────────────────────────
export function BlogList() {
  const { activeClientId, isInitialized } = useClientStore();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const searchId = useId();

  const { q, page } = readArticleListParams(searchParams);

  // The field follows the address (Back, Clear search) but keeps what the user
  // is typing, trailing space included, while the debounce catches up.
  const [searchText, setSearchText] = useState(q);
  const [syncedQ, setSyncedQ] = useState(q);
  // The search this field last sent: its arrival must not overwrite what the
  // user typed after it.
  const [sentQ, setSentQ] = useState<string | null>(null);
  if (q !== syncedQ) {
    setSyncedQ(q);
    if (q === sentQ) setSentQ(null);
    else if (searchText.trim() !== q) setSearchText(q);
  }

  useEffect(() => {
    const next = searchText.trim();
    if (next === q) return;
    const timer = window.setTimeout(() => {
      setSentQ(next);
      router.replace(articleListHref(pathname, searchParams, { q: next, page: 1 }), { scroll: false });
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchText, q, pathname, router, searchParams]);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["articles", activeClientId, { q, page }],
    queryFn: () => articlesApi.list(activeClientId!, undefined, page, ARTICLES_PER_PAGE, q),
    enabled: !!activeClientId && isInitialized,
    staleTime: 30_000,
    // Keep the last page on screen while the next one loads.
    placeholderData: (previous) => previous,
  });

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / ARTICLES_PER_PAGE));
  const filtered = q !== "" || page > 1;

  const noClient = isInitialized && !activeClientId;
  const loading = isLoading || !isInitialized;
  const loaded = isInitialized && !!activeClientId && !isLoading && !isError && !!data;
  // Nothing exists yet: the empty state carries the only primary action.
  const isEmpty = loaded && items.length === 0 && total === 0 && !filtered;
  const noMatch = loaded && items.length === 0 && !isEmpty;
  // One primary per place: the header action shows only beside a loaded list.
  const showHeaderAction = loaded && !isEmpty;

  const goTo = (next: { q?: string; page?: number }) => {
    router.push(articleListHref(pathname, searchParams, next));
  };
  const clearSearch = () => {
    setSearchText("");
    goTo({ q: "", page: 1 });
  };

  return (
    <div>
      <PageHeader
        title="Blog"
        subtitle="Write, publish and schedule your articles."
        actions={
          showHeaderAction ? (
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
          icon={BookOpen}
          title="No articles yet."
          body="Write one yourself, or have one written from your notes."
          action={{ href: NEW_ARTICLE_HREF, children: "New article" }}
        />
      ) : (
        <div className="space-y-6">
          <div role="search" className="max-w-md">
            <Field id={searchId} label="Search articles" hint="Matches article titles.">
              <Input
                type="search"
                className="max-md:min-h-11"
                maxLength={200}
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                autoComplete="off"
                spellCheck={false}
              />
            </Field>
          </div>

          {loading && !data && (
            <SkeletonGroup label="Blog" className="border-t border-border">
              <SkeletonRow className="px-0" />
              <SkeletonRow className="px-0" />
              <SkeletonRow className="px-0" />
            </SkeletonGroup>
          )}

          {isError && !loading && (
            <InlineAlert
              tone="danger"
              action={{ type: "button", onClick: () => void refetch(), children: "Try again" }}
            >
              The articles could not be loaded. Check your connection and try again.
            </InlineAlert>
          )}

          {noMatch &&
            (q ? (
              <EmptyState
                variant="inline"
                title="No articles match this search."
                action={{ type: "button", variant: "secondary", onClick: clearSearch, children: "Clear search" }}
              />
            ) : (
              <EmptyState
                variant="inline"
                title="This page has no articles."
                action={{ type: "button", variant: "secondary", onClick: () => goTo({ page: 1 }), children: "Go to page 1" }}
              />
            ))}

          {!isError && items.length > 0 && (
            <ul className="grid gap-3" aria-busy={loading || undefined}>
              {items.map((article) => (
                <ArticleRow key={article.id} article={article} />
              ))}
            </ul>
          )}

          {!isError && totalPages > 1 && (
            <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-3">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={page <= 1}
                onClick={() => goTo({ page: page - 1 })}
              >
                Previous
              </Button>
              <span className="text-sm text-graphite">
                Page {Math.min(page, totalPages)} of {totalPages}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => goTo({ page: page + 1 })}
              >
                Next
              </Button>
            </nav>
          )}
        </div>
      )}
    </div>
  );
}
