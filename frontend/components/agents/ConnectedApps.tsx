"use client";

import { useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { AccessFacts, AccessLevelTag } from "@/components/agents/AccessRow";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonCard, SkeletonGroup } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { CONNECTED_APPS_KEY, useConnectedApps } from "@/hooks/useConnectedApps";
import {
  CONNECTED_EMPTY,
  CONNECTED_INTRO,
  CONNECTED_LEVEL_LINE,
  CONNECTED_LOAD_FAILED,
  CONNECT_AGAIN_LINE,
  TOKENS_STALE,
  connectedAppName,
  disconnectConsequences,
  disconnectFailure,
  disconnectMessage,
  formatAgentDate,
  lastUsedText,
  sendsBackText,
} from "@/lib/aiAgents";
import { connectedAppsApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { ConnectedApp, ConnectedAppListResponse } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

interface AppRowProps {
  app: ConnectedApp;
  now: Date;
  onDisconnect: (app: ConnectedApp) => void;
  onRemove: (app: ConnectedApp) => void;
  removing: boolean;
}

function AppRow({ app, now, onDisconnect, onRemove, removing }: AppRowProps) {
  const name = connectedAppName(app);
  return (
    <Card as="li" className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h3 className="min-w-0 font-body text-base font-semibold leading-snug text-ink [overflow-wrap:anywhere]">{name}</h3>
          <span className="flex flex-wrap items-center gap-2">
            <AccessLevelTag scope={app.scope} />
            {app.expired && <StatusBadge domain="access" status="expired" />}
          </span>
        </div>
        <AccessFacts
          items={[
            sendsBackText(app.redirect),
            `Connected ${formatAgentDate(asUtcDate(app.created_at))}`,
            lastUsedText(app.last_used_at, now),
          ]}
        />
        {app.expired && <p className="mt-1 font-body text-sm text-ink">{CONNECT_AGAIN_LINE}</p>}
      </div>
      {app.expired ? (
        <Button
          variant="secondary"
          size="sm"
          onClick={() => onRemove(app)}
          loading={removing}
          loadingLabel="Removing"
          aria-label={`Remove ${name}`}
          className="shrink-0 max-md:w-full"
        >
          Remove
        </Button>
      ) : (
        <Button
          variant="quiet"
          size="sm"
          onClick={() => onDisconnect(app)}
          aria-label={`Disconnect ${name}`}
          className="shrink-0 md:min-h-11 max-md:w-full max-md:border-border"
        >
          Disconnect
        </Button>
      )}
    </Card>
  );
}

interface ConnectedAppsProps {
  /** The section's heading. Focus goes there when a row and its button are gone. */
  headingId: string;
  signInHref: string;
}

/** The AI apps that signed in, each with a way to stop it. */
export function ConnectedApps({ headingId, signInHref }: ConnectedAppsProps) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);
  const query = useConnectedApps();
  const apps = query.data?.items;
  const now = new Date(Math.max(query.dataUpdatedAt, query.errorUpdatedAt));
  const [target, setTarget] = useState<ConnectedApp | null>(null);

  // After a disconnect the row's button is gone, so focus goes to the heading.
  const focusHeading = useRef(false);
  const returnFocusRef = useMemo(
    () => ({
      get current(): HTMLElement | null {
        return focusHeading.current ? document.getElementById(headingId) : null;
      },
    }),
    [headingId],
  );

  const end = useMutation({
    // Offline, fail and say so. The default waits without an end.
    networkMode: "always",
    mutationFn: (app: ConnectedApp) => connectedAppsApi.disconnect(app.id),
    onSuccess: async (_data, app) => {
      // A list asked for before this must not bring the row back.
      await queryClient.cancelQueries({ queryKey: CONNECTED_APPS_KEY });
      queryClient.setQueryData<ConnectedAppListResponse>(
        CONNECTED_APPS_KEY,
        (list) => list && { items: list.items.filter((a) => a.id !== app.id) },
      );
      void queryClient.invalidateQueries({ queryKey: CONNECTED_APPS_KEY });
      if (app.expired) {
        document.getElementById(headingId)?.focus();
        addToast(`${connectedAppName(app)} removed.`, "success");
      } else {
        focusHeading.current = true;
        setTarget(null);
        addToast(`${connectedAppName(app)} disconnected.`, "success");
      }
    },
    onError: (_err, app) => {
      void queryClient.invalidateQueries({ queryKey: CONNECTED_APPS_KEY });
      if (app.expired) addToast(`${connectedAppName(app)} was not removed. Try again.`, "error");
    },
  });

  const failure = end.isError && !end.variables.expired ? disconnectFailure(end.error) : null;
  const needsSignIn = failure === "sign_in" || failure === "other_account";

  function openDisconnect(app: ConnectedApp) {
    focusHeading.current = false;
    end.reset();
    setTarget(app);
  }

  return (
    <>
      <p className="mb-6 max-w-prose font-body text-sm text-graphite text-pretty">{CONNECTED_INTRO}</p>
      {query.isError && (
        <InlineAlert
          tone="danger"
          className={apps && "mb-4"}
          action={{ children: "Try again", onClick: () => void query.refetch(), loading: query.isFetching }}
        >
          {apps ? TOKENS_STALE : CONNECTED_LOAD_FAILED}
        </InlineAlert>
      )}
      {apps && apps.length === 0 && <EmptyState variant="inline" {...CONNECTED_EMPTY} />}
      {apps && apps.length > 0 && (
        <>
          <ul aria-label="Connected apps" className="space-y-3">
            {apps.map((app) => (
              <AppRow
                key={app.id}
                app={app}
                now={now}
                onDisconnect={openDisconnect}
                onRemove={(expired) => end.mutate(expired)}
                removing={end.isPending && end.variables.id === app.id && app.expired}
              />
            ))}
          </ul>
          <p className="mt-3 max-w-prose font-body text-sm text-graphite text-pretty">{CONNECTED_LEVEL_LINE}</p>
        </>
      )}
      {query.isPending && (
        <SkeletonGroup label="Connected apps">
          <SkeletonCard lines={1} />
        </SkeletonGroup>
      )}

      <ConfirmDialog
        isOpen={target !== null}
        onClose={() => setTarget(null)}
        onConfirm={() => target && end.mutate(target)}
        title={`Disconnect ${target ? connectedAppName(target) : ""}?`}
        description={target && `${sendsBackText(target.redirect)}. Connected ${formatAgentDate(asUtcDate(target.created_at))}.`}
        consequences={target ? disconnectConsequences(target.scope) : []}
        tone="danger"
        confirmLabel="Disconnect app"
        loadingLabel="Disconnecting"
        isLoading={end.isPending}
        triggerRef={returnFocusRef}
      >
        {target && failure && (
          <InlineAlert
            tone="danger"
            className="mb-6"
            action={needsSignIn ? { children: "Sign in again", href: signInHref } : undefined}
          >
            {disconnectMessage(failure, connectedAppName(target))}
          </InlineAlert>
        )}
      </ConfirmDialog>
    </>
  );
}
