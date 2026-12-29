"use client";

import { useId, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { articlesApi } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import { failureText, isUnclearFailure } from "@/lib/failureText";
import { isPlanBlockedError, planBlockedReason } from "@/lib/plans/blocked";
import { refreshContent } from "@/lib/refreshContent";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";

/** The server's limit for an article title. */
const TITLE_MAX = 500;
/** The notes page with "Article and posts" chosen. */
const WRITE_WITH_AI_HREF = "/campaigns/new?type=blog_full";

/** "Write it myself": a title makes a hidden article, and the editor opens on it. */
function WriteItMyself({ clientId }: { clientId: string }) {
  const router = useRouter();
  const qc = useQueryClient();
  const titleId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const planStatus = useSubscriptionStatus();
  const showUpgradePrompt = useUIStore((s) => s.showUpgradePrompt);
  const [title, setTitle] = useState("");
  const [titleError, setTitleError] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: (name: string) => articlesApi.create({ client_id: clientId, title: name }),
    onSuccess: (article) => {
      qc.setQueryData(["article", article.id], article);
      refreshContent(qc);
    },
    onError: (err) => {
      // The article may be there although its answer was lost.
      if (isUnclearFailure(err)) refreshContent(qc);
      if (!isPlanBlockedError(err)) return;
      showUpgradePrompt(err.message);
      void qc.invalidateQueries({ queryKey: ["subscription"] });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (create.isPending || create.isSuccess) return;
    const name = title.trim();
    if (!name) {
      setTitleError("Give the article a title.");
      inputRef.current?.focus();
      return;
    }
    const blocked = planBlockedReason(planStatus, "long");
    if (blocked) {
      showUpgradePrompt(blocked);
      return;
    }
    create.mutate(name, { onSuccess: (article) => router.push(`/articles/${article.id}`) });
  };

  const failed = create.isError && !isPlanBlockedError(create.error);

  return (
    <Card as="section" padding="lg" aria-labelledby={`${titleId}-heading`}>
      <h2 id={`${titleId}-heading`} className="font-body text-base font-semibold leading-snug text-ink">
        Write it myself
      </h2>
      <p className="mt-1 text-sm text-graphite text-pretty">
        Start with a title. The article stays hidden until you publish or schedule it.
      </p>
      <form onSubmit={submit} noValidate className="mt-6 space-y-6">
        <Field id={titleId} label="Title" error={titleError}>
          <Input
            ref={inputRef}
            value={title}
            maxLength={TITLE_MAX}
            autoComplete="off"
            onChange={(e) => {
              setTitle(e.target.value);
              if (titleError) setTitleError(null);
            }}
            className="font-display text-2xl font-bold leading-snug"
          />
        </Field>
        {failed && (
          <InlineAlert
            tone="danger"
            action={isUnclearFailure(create.error) ? { href: "/articles", children: "Open Blog" } : undefined}
          >
            {isUnclearFailure(create.error)
              ? "We did not hear back, so the article may already be there. Look in Blog before you try again."
              : failureText(create.error)}
          </InlineAlert>
        )}
        {/* Stays busy until the editor opens, so a second press makes no second article. */}
        <Button type="submit" loading={create.isPending || create.isSuccess} loadingLabel="Opening the editor">
          Start writing
        </Button>
      </form>
    </Card>
  );
}

/** "New article": write it yourself, or have it written from notes in a Campaign. */
export function NewArticle() {
  const activeClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients) ?? [];
  const isInitialized = useClientStore((s) => s.isInitialized);
  const loadFailed = useClientStore((s) => s.loadFailed);
  const aiHeadingId = useId();
  const clientName = clients.find((c) => c.id === activeClientId)?.name;

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="New article"
        subtitle={clientName ? `For ${clientName}` : undefined}
        back={{ href: "/articles", label: "Back to Blog" }}
      />

      {!activeClientId && !isInitialized ? (
        <SkeletonGroup label="New article" className="space-y-4">
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-28 w-full" />
        </SkeletonGroup>
      ) : !activeClientId && loadFailed ? (
        // Do not tell someone with Clients to create one.
        <InlineAlert tone="danger">Your Clients could not be loaded. Refresh the page to try again.</InlineAlert>
      ) : !activeClientId ? (
        <div className="space-y-4">
          <p className="text-sm text-ink text-pretty">Create a Client first. Everything you make belongs to one.</p>
          <Button href="/clients/new">New client</Button>
        </div>
      ) : (
        <div className="space-y-4">
          <WriteItMyself clientId={activeClientId} />
          <Card as="section" padding="lg" aria-labelledby={aiHeadingId}>
            <h2 id={aiHeadingId} className="font-body text-base font-semibold leading-snug text-ink">
              Write with AI
            </h2>
            <p className="mt-1 text-sm text-graphite text-pretty">
              Paste notes or talk them through. PersonPress makes a Campaign with the article and its posts, and you
              review it before anything goes out.
            </p>
            <Button href={WRITE_WITH_AI_HREF} variant="secondary" className="mt-6">
              Start from notes
            </Button>
          </Card>
        </div>
      )}
    </div>
  );
}
