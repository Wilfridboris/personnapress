"use client";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Disclosure } from "@/components/ui/Disclosure";
import { EmptyState } from "@/components/ui/EmptyState";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  TOKENS_EMPTY_LINE,
  TOKEN_EXPIRED_LINE,
  accessLevelLabel,
  formatAgentDate,
  groupAgentTokens,
  lastUsedText,
} from "@/lib/aiAgents";
import { accessDisplayStatus } from "@/lib/status";
import type { AgentToken } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

export const replaceButtonId = (tokenId: string) => `replace-token-${tokenId}`;

interface TokenActions {
  onRevoke: (token: AgentToken) => void;
  onReplace: (token: AgentToken) => void;
  /** Why no more tokens can be created. */
  createDisabledReason?: string;
  /** The time every date is judged by. */
  now: Date;
}

/** Facts on one line with full stops from md up, one per line below. */
function Facts({ items }: { items: string[] }) {
  return (
    <p className="mt-1 font-body text-[0.8125rem] leading-normal text-graphite">
      {items.map((item) => (
        <span key={item} className="block md:inline">
          {item}
          <span className="max-md:hidden">. </span>
        </span>
      ))}
    </p>
  );
}

function tokenFacts(token: AgentToken, status: string | undefined, now: Date): string[] {
  const facts = [`Starts with ${token.token_prefix}`];
  if (status === "revoked") {
    facts.push(`Revoked ${formatAgentDate(asUtcDate(token.revoked_at!))}`);
  } else if (!token.expires_at) {
    facts.push("No expiry");
  } else {
    const date = formatAgentDate(asUtcDate(token.expires_at));
    facts.push(status === "expired" ? `Expired ${date}` : `Expires ${date}`);
  }
  facts.push(lastUsedText(token.last_used_at, now));
  return facts;
}

function TokenRow({ token, onRevoke, onReplace, createDisabledReason, now }: TokenActions & { token: AgentToken }) {
  const status = accessDisplayStatus(token, now)?.key;
  const usable = status !== "expired" && status !== "revoked";

  return (
    <Card as="li" className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h3 className="min-w-0 font-body text-base font-semibold leading-snug text-ink [overflow-wrap:anywhere]">
            {token.name}
          </h3>
          <span className="flex flex-wrap items-center gap-2">
            <span className="border border-ink px-1.5 font-body text-xs leading-5 text-ink">
              {accessLevelLabel(token.scope)}
            </span>
            {status && <StatusBadge domain="access" status={status} />}
          </span>
        </div>
        <Facts items={tokenFacts(token, status, now)} />
        {status === "expired" && <p className="mt-1 font-body text-sm text-ink">{TOKEN_EXPIRED_LINE}</p>}
      </div>
      {usable && (
        <Button variant="quiet" size="sm" onClick={() => onRevoke(token)} className="shrink-0 md:min-h-11 max-md:w-full max-md:border-border">
          Revoke{" "}
          <span className="sr-only">{token.name}</span>
        </Button>
      )}
      {status === "expired" && (
        <Button
          id={replaceButtonId(token.id)}
          variant="secondary"
          size="sm"
          onClick={() => onReplace(token)}
          disabledReason={createDisabledReason}
          className="shrink-0 max-md:w-full"
        >
          Create a replacement{" "}
          <span className="sr-only">for {token.name}</span>
        </Button>
      )}
    </Card>
  );
}

interface AgentTokenListProps extends TokenActions {
  tokens: AgentToken[];
}

export function AgentTokenList({ tokens, ...actions }: AgentTokenListProps) {
  const { current, past } = groupAgentTokens(tokens, actions.now);

  return (
    <>
      {current.length > 0 ? (
        <ul aria-label="Access tokens" className="space-y-3">
          {current.map((token) => (
            <TokenRow key={token.id} token={token} {...actions} />
          ))}
        </ul>
      ) : (
        <EmptyState
          variant="inline"
          title={past.length > 0 ? "No active access tokens." : "No access tokens yet."}
          body={TOKENS_EMPTY_LINE}
        />
      )}
      {past.length > 0 && (
        <Disclosure label={`Past tokens (${past.length})`} className="mt-4" buttonClassName="-ml-2" panelClassName="mt-2">
          <ul aria-label="Past tokens" className="space-y-3">
            {past.map((token) => (
              <TokenRow key={token.id} token={token} {...actions} />
            ))}
          </ul>
        </Disclosure>
      )}
    </>
  );
}
