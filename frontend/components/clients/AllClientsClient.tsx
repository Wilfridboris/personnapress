"use client";

import { useEffect, useRef, useState } from "react";
import { Check, CircleCheck, Loader2, Plus } from "lucide-react";
import { clientsApi } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { allowanceUsageLine } from "@/lib/plans/blocked";
import { usePlanBlockedReason } from "@/hooks/useSubscription";
import { cn } from "@/lib/utils";
import type { BrandVoiceProfileStatus, ClientListItem } from "@/lib/types";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/Button";
import { Card, CardLink } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonCard, SkeletonGroup } from "@/components/ui/Skeleton";
import { clientTabHref } from "@/components/clients/ClientDetailTabs";

interface AllClientsClientProps {
  /**
   * Set when `/clients` was opened with `?error=` (a connection callback whose
   * state check failed). The page then leads with a fixed notice.
   */
  connectionError?: boolean;
}

export const CONNECTION_NOTICE_TITLE = "The connection did not finish";

/**
 * All clients (kit section 3, D9): every Client of the user as a kit Card with
 * its website, Campaign count, brand voice status and which one is active.
 * Opening a Client makes it the active one. The list renders from the store at
 * once and refreshes from the API on arrival, so counts are current.
 */
export function AllClientsClient({ connectionError = false }: AllClientsClientProps) {
  const clients = useClientStore((s) => s.clients);
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const loadFailed = useClientStore((s) => s.loadFailed);
  const planAtLimit = useClientStore((s) => s.planAtLimit);
  const clientLimit = useClientStore((s) => s.clientLimit);
  const setActiveClientId = useClientStore((s) => s.setActiveClientId);
  const [reloading, setReloading] = useState(false);
  // A reply that lands after the page has gone changes nothing.
  const mountedRef = useRef(true);

  async function refresh() {
    try {
      const data = await clientsApi.list();
      if (!mountedRef.current) return;
      const store = useClientStore.getState();
      store.setClients(data.clients);
      store.setPlanInfo(data.plan_at_limit, data.plan_tier, data.client_limit);
      store.setLoadFailed(false);
      store.setInitialized();
    } catch {
      if (!mountedRef.current) return;
      // A list already on screen stays; an empty store says the load failed.
      const store = useClientStore.getState();
      if (store.clients.length === 0) {
        store.setLoadFailed(true);
        store.setInitialized();
      }
    }
  }

  useEffect(() => {
    mountedRef.current = true;
    // Fetched on mount, outside render; the store update re-renders the list.
    void refresh();
    return () => {
      mountedRef.current = false;
    };
  }, []);

  async function retry() {
    setReloading(true);
    await refresh();
    if (mountedRef.current) setReloading(false);
  }

  // A trial that ended, a payment due or a canceled plan cannot add a Client (s37).
  const planBlocked = usePlanBlockedReason();
  // "2 of 5 Clients used." whenever a limit applies, not only at the limit.
  const clientUsage = isInitialized
    ? allowanceUsageLine(clients.length, clientLimit > 0 ? clientLimit : null, "Clients", "")
    : null;

  const activeHref = activeClientId ? clientTabHref(activeClientId, "connections") : null;

  return (
    <div>
      <PageHeader
        title="All clients"
        subtitle="Every brand you publish for. Open one to make it your active Client."
        actions={
          <>
            {clientUsage && <p className="text-sm text-graphite">{clientUsage}</p>}
            {planAtLimit && !planBlocked ? (
              <Button href={CHOOSE_PLAN_HREF} variant="secondary">
                See plans
              </Button>
            ) : (
              <Button href="/clients/new" iconStart={Plus} disabledReason={planBlocked ?? undefined}>
                New client
              </Button>
            )}
          </>
        }
      />

      {connectionError && (
        <InlineAlert
          tone="danger"
          title={CONNECTION_NOTICE_TITLE}
          className="mb-8"
          // The action waits for the client list, so it never changes inside the alert.
          action={
            isInitialized && activeHref ? { href: activeHref, children: "Open connections" } : undefined
          }
        >
          PersonnaPress could not tell which client this sign-in was for, so nothing was connected. This can happen
          when the sign-in takes too long or is finished in another tab. Open the client&apos;s connections and
          connect again.
        </InlineAlert>
      )}

      {!isInitialized ? (
        <SkeletonGroup label="clients">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <SkeletonCard lines={2} />
            <SkeletonCard lines={2} />
            <SkeletonCard lines={2} />
          </div>
        </SkeletonGroup>
      ) : clients.length === 0 && loadFailed ? (
        <InlineAlert
          tone="danger"
          title="Your clients did not load."
          action={{ onClick: retry, loading: reloading, loadingLabel: "Loading", children: "Try again" }}
        >
          Check your connection and try again.
        </InlineAlert>
      ) : clients.length === 0 ? (
        <EmptyState
          title="No clients yet."
          body="Add a Client to write in its brand voice and post to its accounts."
          action={{
            href: "/clients/new",
            iconStart: Plus,
            children: "New client",
            disabledReason: planBlocked ?? undefined,
          }}
        />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label="Clients">
          {clients.map((client) => (
            <ClientListCard
              key={client.id}
              client={client}
              active={client.id === activeClientId}
              onOpen={() => setActiveClientId(client.id)}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

const VOICE_STATUS: Record<BrandVoiceProfileStatus, string> = {
  ready: "Brand voice ready",
  analyzing: "Building brand voice",
  incomplete: "No brand voice yet",
};

function websiteHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function ClientListCard({ client, active, onOpen }: { client: ClientListItem; active: boolean; onOpen: () => void }) {
  const status = client.brand_voice_profile_status;
  const campaigns = client.campaign_count;
  return (
    <Card as="li" interactive tone={active ? "active" : "default"} padding="lg" className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <h2 className="min-w-0 break-words text-base font-semibold leading-snug">
          <CardLink href={`/clients/${client.id}`} onClick={onOpen}>
            {client.name}
          </CardLink>
        </h2>
        {active && (
          <span className="inline-flex shrink-0 items-center gap-1 border border-ink bg-white px-2 py-0.5 text-xs font-medium text-ink">
            <Check className="size-3 shrink-0" aria-hidden="true" />
            Active
          </span>
        )}
      </div>
      {client.website_url ? (
        <p className="break-all text-sm text-graphite">{websiteHost(client.website_url)}</p>
      ) : (
        <p className="text-sm text-graphite">No website</p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border pt-3 text-[0.8125rem] text-ink">
        <span>{campaigns === 1 ? "1 Campaign" : `${campaigns} Campaigns`}</span>
        <span className={cn("inline-flex items-center gap-1.5", status === "ready" ? "text-success" : "text-graphite")}>
          {status === "ready" && <CircleCheck className="size-3.5 shrink-0" aria-hidden="true" />}
          {status === "analyzing" && <Loader2 className="size-3.5 shrink-0 motion-safe:animate-spin" aria-hidden="true" />}
          {VOICE_STATUS[status] ?? VOICE_STATUS.incomplete}
        </span>
      </div>
    </Card>
  );
}
