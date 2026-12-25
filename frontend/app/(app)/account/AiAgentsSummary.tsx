"use client";

import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { useAgentTokens } from "@/hooks/useAgentTokens";
import { useConnectedApps } from "@/hooks/useConnectedApps";
import {
  ACCESS_CHECK_FAILED,
  ACCESS_STALE,
  SECTION_INTRO,
  NO_ACCESS_LINE,
  accessSummary,
} from "@/lib/aiAgents";
import { AI_AGENTS_HREF } from "@/lib/aiAgentsSwitch";
import { APIError } from "@/lib/api";

interface AiAgentsSummaryProps {
  /** Runs once, when the status line has its final height. */
  onSettled?: () => void;
}

/** Says whether any AI app has access. The controls are on the page behind the button. */
export function AiAgentsSummary({ onSettled }: AiAgentsSummaryProps) {
  const { query: tokens, now } = useAgentTokens();
  const apps = useConnectedApps();
  const isPending = tokens.isPending || apps.isPending;
  // The server has the feature off while this site shows it: there is nothing to say, and nothing is broken.
  const isOff = apps.error instanceof APIError && apps.error.status === 404;
  // Half an answer would leave out an app that has access, so it counts as none.
  const summary = tokens.data && apps.data ? accessSummary(tokens.data.items, apps.data.items, now) : null;
  const isStale = tokens.isError || apps.isError;

  const onSettledRef = useRef(onSettled);
  useEffect(() => {
    onSettledRef.current = onSettled;
  });
  useEffect(() => {
    if (!isPending) onSettledRef.current?.();
  }, [isPending]);

  return (
    <>
      <p className="mb-2 max-w-prose font-body text-sm text-graphite text-pretty">{SECTION_INTRO}</p>
      {isPending ? (
        <div aria-busy="true" aria-label="Loading who has access" className="mb-4 flex h-5 items-center">
          <Skeleton className="h-4 w-64 max-w-full" />
        </div>
      ) : isOff ? null : (
        <p
          className={`mb-4 max-w-prose font-body text-sm text-pretty [overflow-wrap:anywhere] ${summary ? "text-ink" : "text-graphite"}`}
        >
          {summary ?? ACCESS_CHECK_FAILED}
          {summary && isStale && <span className="block text-graphite">{ACCESS_STALE}</span>}
        </p>
      )}
      <Button variant="secondary" href={AI_AGENTS_HREF}>
        {summary === NO_ACCESS_LINE ? "Set up AI agents" : "Manage AI agents"}
      </Button>
    </>
  );
}
