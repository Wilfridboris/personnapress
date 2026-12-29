"use client";

import { useId, useState } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { publishingApi } from "@/lib/api";
import { githubStartHref, githubWayOn, needsGitHubSignIn } from "@/lib/githubSignIn";

export interface GitHubRepositories {
  repos: { full_name: string; private: boolean }[];
}

interface Props {
  clientId: string;
  list: UseQueryResult<GitHubRepositories>;
  /** The repository posts go to now, or null while none is chosen. */
  current: string | null;
  /** On the way to GitHub. */
  leaving: boolean;
  leave: (url: string) => void;
  onSaved: (repository: string) => void | Promise<void>;
  /** Close without a change. Left out while a repository has to be chosen. */
  onCancel?: () => void;
}

/** Where a connected GitHub account publishes. Nothing changes before "Use this repository". */
export function GitHubRepositoryPicker({ clientId, list, current, leaving, leave, onSaved, onCancel }: Props) {
  const selectId = useId();
  const [picked, setPicked] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const repositories = list.data?.repos ?? [];
  const wanted = picked ?? current;
  const value = repositories.some((r) => r.full_name === wanted) ? wanted : null;
  const opening = { loading: leaving, loadingLabel: "Opening GitHub" };

  async function save() {
    if (!value) return;
    setSaving(true);
    setError(null);
    try {
      await publishingApi.selectGitHubRepo(clientId, value);
      await onSaved(value);
    } catch (e: unknown) {
      setError(e instanceof Error && e.message ? e.message : "Could not save the repository. Try again.");
      // The list then says what has to be done at GitHub.
      if (githubWayOn(clientId, e)) void list.refetch();
    } finally {
      setSaving(false);
    }
  }

  let content;
  if (list.isLoading) {
    content = (
      <SkeletonGroup label="repositories">
        <Skeleton className="h-11 w-full" />
      </SkeletonGroup>
    );
  } else if (needsGitHubSignIn(list.error)) {
    content = (
      <InlineAlert
        tone="act"
        action={{ children: "Sign in to GitHub", onClick: () => leave(githubStartHref(clientId)), ...opening }}
      >
        Sign in to GitHub to see the repositories you can write to.
      </InlineAlert>
    );
  } else if (list.error) {
    content = (
      <InlineAlert
        tone="danger"
        action={{
          children: "Try again",
          onClick: () => void list.refetch(),
          loading: list.isFetching,
          loadingLabel: "Loading",
        }}
      >
        Could not load your repositories.
      </InlineAlert>
    );
  } else if (repositories.length === 0) {
    content = (
      <InlineAlert
        tone="act"
        action={{
          children: "Add repositories on GitHub",
          onClick: () => leave(githubStartHref(clientId, { install: true })),
          ...opening,
        }}
      >
        PersonPress cannot open a repository you can write to. Add one on GitHub, or ask an owner for write access.
      </InlineAlert>
    );
  } else {
    content = (
      <>
        <div>
          <label htmlFor={selectId} className="block text-label text-graphite">
            Repository to publish to
          </label>
          <select
            id={selectId}
            value={value ?? ""}
            onChange={(e) => {
              setPicked(e.target.value);
              setError(null);
            }}
            disabled={saving}
            className="min-h-11 w-full border-b border-ink bg-transparent py-2 font-mono text-base text-ink md:text-sm"
          >
            <option value="" disabled>
              Choose a repository
            </option>
            {repositories.map((repo) => (
              <option key={repo.full_name} value={repo.full_name}>
                {repo.full_name}
                {repo.private ? " (private)" : ""}
              </option>
            ))}
          </select>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        <Button
          size="sm"
          onClick={save}
          loading={saving}
          loadingLabel="Saving"
          disabledReason={
            !value ? "Choose a repository first." : value === current ? "Posts already go to this repository." : undefined
          }
        >
          Use this repository
        </Button>
      </>
    );
  }

  return (
    <div className="mt-4 space-y-3 border-t border-border pt-4">
      {content}
      {!list.isLoading && (
        <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
          {!needsGitHubSignIn(list.error) && (
            <button
              type="button"
              onClick={() => leave(githubStartHref(clientId, { choose: true }))}
              disabled={saving || leaving}
              className="text-left text-xs text-graphite underline underline-offset-2 transition-colors hover:text-ink disabled:opacity-40 max-md:min-h-[44px]"
            >
              Refresh this list or use another GitHub account
            </button>
          )}
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              disabled={saving || leaving}
              className="text-xs text-graphite underline underline-offset-2 transition-colors hover:text-ink disabled:opacity-40 max-md:min-h-[44px]"
            >
              Keep the current repository
            </button>
          )}
        </div>
      )}
    </div>
  );
}
