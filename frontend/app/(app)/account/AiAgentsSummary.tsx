"use client";

import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { useAgentTokens } from "@/hooks/useAgentTokens";
import {
  ACCESS_CHECK_FAILED,
  ACCESS_STALE,
  SECTION_INTRO,
  accessSummary,
  groupAgentTokens,
} from "@/lib/aiAgents";
import { AI_AGENTS_HREF } from "@/lib/aiAgentsSwitch";

interface AiAgentsSummaryProps {
  /** Runs once, when the status line has its final height. */
  onSettled?: () => void;
}

/** Says whether any AI app has access. The controls are on the page behind the button. */
export function AiAgentsSummary({ onSettled }: AiAgentsSummaryProps) {
  const { query, now } = useAgentTokens();
  const { data, isPending, isError } = query;
  const noAccess = data !== undefined && groupAgentTokens(data.items, now).active.length === 0;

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
      ) : (
        <p
          className={`mb-4 max-w-prose font-body text-sm text-pretty [overflow-wrap:anywhere] ${data ? "text-ink" : "text-graphite"}`}
        >
          {data ? accessSummary(data.items, now) : ACCESS_CHECK_FAILED}
          {data && isError && <span className="block text-graphite">{ACCESS_STALE}</span>}
        </p>
      )}
      <Button variant="secondary" href={AI_AGENTS_HREF}>
        {noAccess ? "Set up AI agents" : "Manage AI agents"}
      </Button>
    </>
  );
}
