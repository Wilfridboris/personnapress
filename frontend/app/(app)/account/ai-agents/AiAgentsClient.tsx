"use client";

import { useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { AgentTokenList, replaceButtonId } from "@/components/agents/AgentTokenList";
import { CREATE_TOKEN_BUTTON_ID, ConnectAiApp } from "@/components/agents/ConnectAiApp";
import { ConnectedApps } from "@/components/agents/ConnectedApps";
import { CreateTokenDialog } from "@/components/agents/CreateTokenDialog";
import { RevealTokenDialog } from "@/components/agents/RevealTokenDialog";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCard, SkeletonGroup } from "@/components/ui/Skeleton";
import { AGENT_TOKENS_KEY, agentTokensQuery, useAgentTokens } from "@/hooks/useAgentTokens";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import {
  ACCESS_SHEET,
  ACCESS_SHEET_NOTE,
  MAX_ACTIVE_TOKENS,
  PAGE_SUBTITLE,
  REPLACES_FULL_LINE,
  REVOKE_MESSAGES,
  TOKENS_INTRO,
  TOKENS_LOAD_FAILED,
  TOKENS_STALE,
  TOKEN_LIMIT_REASON,
  agentsPlanBlockedLine,
  groupAgentTokens,
  revokeConsequences,
  revokeFailure,
  type RevokeFailure,
} from "@/lib/aiAgents";
import { MCP_GUIDE_HREF } from "@/lib/aiAgentsSwitch";
import { ANY_APP_SNIPPETS, type AiAppId, type AiAppSnippet } from "@/lib/aiApps";
import { agentTokensApi } from "@/lib/api";
import { signInAgainHref } from "@/lib/loginReturn";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { AgentToken, AgentTokenListResponse } from "@/lib/types";

const NEW_TOKEN_BUTTON_ID = "new-access-token";
const CONNECTED_HEADING_ID = "connected-apps-heading";

const noopSubscribe = () => () => {};

interface FormState {
  /** The app whose steps are open, to come back to after signing in again. */
  app?: AiAppId;
  name: string;
  snippets: readonly AiAppSnippet[];
  note?: string;
}

/** Why a token was not revoked, or why nobody can tell. */
class RevokeError extends Error {
  constructor(readonly reason: RevokeFailure) {
    super(reason);
  }
}

interface SectionProps {
  id: string;
  title: string;
  action?: ReactNode;
  /** Focus moves to the heading when what had it is gone. */
  focusable?: boolean;
  children: ReactNode;
}

function Section({ id, title, action, focusable, children }: SectionProps) {
  return (
    <section aria-labelledby={id}>
      <div className="mb-4 flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <h2 id={id} tabIndex={focusable ? -1 : undefined} className="font-display text-2xl font-bold leading-[1.2] text-ink">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

interface AiAgentsClientProps {
  initialApp: AiAppId | null;
}

export function AiAgentsClient({ initialApp }: AiAgentsClientProps) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);
  const { query: tokensQuery, now } = useAgentTokens();
  // The app shell can have the plan before this page hydrates; the server never
  // does, so the line waits until the two can match.
  const hydrated = useSyncExternalStore(noopSubscribe, () => true, () => false);
  const planStatus = useSubscriptionStatus();
  const planLine = hydrated ? agentsPlanBlockedLine(planStatus) : null;

  const [form, setForm] = useState<FormState | null>(null);
  // The raw token lives here and nowhere else, until its dialog closes.
  const [created, setCreated] = useState<{ token: string; snippets: readonly AiAppSnippet[] } | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<AgentToken | null>(null);

  // Where focus goes when a dialog closes. Kept as an id: a refetch can
  // replace the button (its limit reason comes and goes) while a dialog is open.
  const returnToId = useRef<string | null>(null);
  const returnFocusRef = useMemo(
    () => ({
      get current(): HTMLElement | null {
        return returnToId.current ? document.getElementById(returnToId.current) : null;
      },
    }),
    [],
  );

  const tokens = tokensQuery.data?.items;
  const atLimit = tokens !== undefined && groupAgentTokens(tokens, now).active.length >= MAX_ACTIVE_TOKENS;
  const createDisabledReason = atLimit ? TOKEN_LIMIT_REASON : undefined;

  function openForm(openerId: string, next: FormState) {
    returnToId.current = openerId;
    setForm(next);
  }

  function handleCreated(token: string) {
    setCreated({ token, snippets: form?.snippets ?? ANY_APP_SNIPPETS });
    setForm(null);
    void queryClient.invalidateQueries({ queryKey: AGENT_TOKENS_KEY });
  }

  function closeReveal(copied: boolean) {
    setCreated(null);
    // A token nobody copied is not a success.
    if (copied) addToast("Token created.", "success");
  }

  const revoke = useMutation({
    // Offline, fail and say so. The default waits in "Revoking" without an end.
    networkMode: "always",
    mutationFn: async (token: AgentToken) => {
      try {
        await agentTokensApi.revoke(token.id);
      } catch (err) {
        const failure = revokeFailure(err);
        if (failure !== "check") throw new RevokeError(failure);
        // Only the list can tell. It keeps revoked tokens, so a missing one
        // means another account is signed in now, not that it was revoked.
        await queryClient.cancelQueries({ queryKey: AGENT_TOKENS_KEY });
        const fresh = await queryClient.fetchQuery(agentTokensQuery).catch(() => null);
        const found = fresh?.items.find((t) => t.id === token.id);
        if (found?.revoked_at) return;
        throw new RevokeError(fresh && !found ? "other_account" : "unconfirmed");
      }
    },
    onSuccess: (_data, token) => {
      const now = new Date().toISOString();
      queryClient.setQueryData<AgentTokenListResponse>(AGENT_TOKENS_KEY, (list) =>
        list && { items: list.items.map((t) => (t.id === token.id ? { ...t, revoked_at: t.revoked_at ?? now } : t)) },
      );
      void queryClient.invalidateQueries({ queryKey: AGENT_TOKENS_KEY });
      // The row loses its button, so focus moves to "New token".
      returnToId.current = NEW_TOKEN_BUTTON_ID;
      setRevokeTarget(null);
      addToast("Token revoked.", "success");
    },
  });

  const revokeProblem = revoke.error instanceof RevokeError ? revoke.error.reason : null;
  const revokeNeedsSignIn = revokeProblem === "sign_in" || revokeProblem === "other_account";

  function openRevoke(token: AgentToken) {
    // Closing without revoking goes back to the row's own button.
    returnToId.current = null;
    revoke.reset();
    setRevokeTarget(token);
  }

  return (
    <>
      <PageHeader
        title="AI agents"
        subtitle={PAGE_SUBTITLE}
        back={{ href: "/account", label: "Back to Account" }}
      />
      {planLine && (
        <InlineAlert tone="info" className="mb-8">
          {planLine}
        </InlineAlert>
      )}

      <div className="space-y-12">
        <Section id="agent-access-heading" title="What agents can do">
          <Card tone="sunken" padding="lg" className="divide-y divide-ink py-0">
            {ACCESS_SHEET.map((group) => (
              <div key={group.title} className="py-6">
                <h3 className="font-body text-base font-semibold text-ink">{group.title}</h3>
                <ul className="mt-2 max-w-prose list-disc space-y-1 pl-5 font-body text-sm leading-relaxed text-ink marker:text-graphite">
                  {group.items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            ))}
          </Card>
          <p className="mt-3 max-w-prose font-body text-sm text-graphite text-pretty">{ACCESS_SHEET_NOTE}</p>
        </Section>

        <Section id="connect-app-heading" title="Connect an AI app">
          <p className="mb-4 max-w-prose font-body text-sm text-graphite text-pretty">
            The{" "}
            {/* A new tab: leaving the page would lose a new token that is shown once. */}
            <a
              href={MCP_GUIDE_HREF}
              target="_blank"
              rel="noopener noreferrer"
              className="text-ink underline underline-offset-2 hover:text-graphite transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            >
              setup guide <span className="sr-only">(opens in a new tab)</span>
            </a>{" "}
            has example requests, limits and help with common problems.
          </p>
          <ConnectAiApp
            initialApp={initialApp}
            createDisabledReason={createDisabledReason}
            onCreateToken={(app) => openForm(CREATE_TOKEN_BUTTON_ID, { app: app.id, name: app.tokenName, snippets: app.tokenSnippets })}
          />
        </Section>

        <Section id={CONNECTED_HEADING_ID} title="Connected apps" focusable>
          <ConnectedApps headingId={CONNECTED_HEADING_ID} signInHref={signInAgainHref(initialApp)} />
        </Section>

        <Section
          id="access-tokens-heading"
          title="Access tokens"
          action={
            <Button
              id={NEW_TOKEN_BUTTON_ID}
              variant="secondary"
              iconStart={Plus}
              onClick={() => openForm(NEW_TOKEN_BUTTON_ID, { name: "", snippets: ANY_APP_SNIPPETS })}
              disabledReason={createDisabledReason}
              className="max-md:w-full"
            >
              New token
            </Button>
          }
        >
          <p className="mb-6 max-w-prose font-body text-sm text-graphite text-pretty">{TOKENS_INTRO}</p>
          {tokensQuery.isError && (
            <InlineAlert
              tone="danger"
              className={tokens && "mb-4"}
              action={{
                children: "Try again",
                onClick: () => void tokensQuery.refetch(),
                loading: tokensQuery.isFetching,
              }}
            >
              {tokens ? TOKENS_STALE : TOKENS_LOAD_FAILED}
            </InlineAlert>
          )}
          {tokens && (
            <AgentTokenList
              tokens={tokens}
              now={now}
              onRevoke={openRevoke}
              onReplace={(token) =>
                openForm(replaceButtonId(token.id), {
                  name: token.name,
                  snippets: ANY_APP_SNIPPETS,
                  note: token.scope === "full" ? REPLACES_FULL_LINE : undefined,
                })
              }
              createDisabledReason={createDisabledReason}
            />
          )}
          {tokensQuery.isPending && (
            <SkeletonGroup label="Access tokens" className="space-y-3">
              <SkeletonCard lines={1} />
              <SkeletonCard lines={1} />
            </SkeletonGroup>
          )}
        </Section>
      </div>

      {form && (
        <CreateTokenDialog
          initialName={form.name}
          note={form.note}
          signInHref={signInAgainHref(form.app ?? initialApp)}
          onClose={() => setForm(null)}
          onCreated={handleCreated}
          triggerRef={returnFocusRef}
        />
      )}
      {created && (
        <RevealTokenDialog
          token={created.token}
          snippets={created.snippets}
          onClose={closeReveal}
          triggerRef={returnFocusRef}
        />
      )}
      <ConfirmDialog
        isOpen={revokeTarget !== null}
        onClose={() => setRevokeTarget(null)}
        onConfirm={() => revokeTarget && revoke.mutate(revokeTarget)}
        title={`Revoke ${revokeTarget?.name ?? ""}?`}
        description={revokeTarget && `This token starts with ${revokeTarget.token_prefix}.`}
        consequences={revokeTarget ? revokeConsequences(revokeTarget.scope) : []}
        irreversible
        tone="danger"
        confirmLabel="Revoke token"
        loadingLabel="Revoking"
        isLoading={revoke.isPending}
        triggerRef={returnFocusRef}
      >
        {revokeProblem && (
          <InlineAlert
            tone="danger"
            className="mb-6"
            action={revokeNeedsSignIn ? { children: "Sign in again", href: signInAgainHref(initialApp) } : undefined}
          >
            {REVOKE_MESSAGES[revokeProblem]}
          </InlineAlert>
        )}
      </ConfirmDialog>
    </>
  );
}
