"use client";

import { useEffect, useSyncExternalStore } from "react";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { ChooseWhereStep } from "@/components/media/ChooseWhereStep";
import { MediaFlow } from "@/components/media/MediaFlow";
import { useClientStore } from "@/lib/stores/useClientStore";

const subscribeNothing = () => () => undefined;

/**
 * "Post my media" (kit 5.3, batch 10): step 1 stages files for the active
 * Client; step 2 chooses where they go; step 3 is the Campaign page.
 */
export default function PostMyMediaPage() {
  // The segment's loading.tsx is the Suspense boundary useSearchParams needs.
  const searchParams = useSearchParams();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients) ?? [];
  const isInitialized = useClientStore((s) => s.isInitialized);
  const setActiveClientId = useClientStore((s) => s.setActiveClientId);
  // The staged batch lives in sessionStorage: read it only in the browser.
  const inBrowser = useSyncExternalStore(subscribeNothing, () => true, () => false);
  const clientName = clients.find((c) => c.id === activeClientId)?.name;
  // A sign-in started from step 2 returns with its Client (`client`, from the
  // validated state cookie). When that is another of the user's Clients, switch
  // to it so step 2 finds its own files; an unknown Client only drops step 2.
  const returnClient = searchParams.get("client");
  const returnClientKnown = !!returnClient && clients.some((c) => c.id === returnClient);
  const switching = returnClientKnown && returnClient !== activeClientId;
  const waitingForClients = !!returnClient && !returnClientKnown && !isInitialized;
  useEffect(() => {
    if (switching && returnClient) setActiveClientId(returnClient);
  }, [switching, returnClient, setActiveClientId]);
  const clientMismatch = !!returnClient && returnClient !== activeClientId;
  const initialStep = searchParams.get("step") === "2" && !clientMismatch ? 2 : 1;

  return (
    <div data-testid="post-my-media-page" className="mx-auto max-w-3xl">
      <PageHeader
        title="Post my media"
        subtitle={clientName ? `For ${clientName}` : undefined}
        back={{ href: "/campaigns", label: "Back to Content" }}
      />

      {!inBrowser || (!activeClientId && !isInitialized) || switching || waitingForClients ? (
        <SkeletonGroup label="Post my media" className="space-y-8">
          <Skeleton className="h-6 w-80 max-w-full" />
          <Skeleton className="h-56 w-full" />
        </SkeletonGroup>
      ) : !activeClientId ? (
        <div className="space-y-4">
          <p className="text-sm text-ink text-pretty">Create a Client first. Everything you make belongs to one.</p>
          <Button href="/clients/new">New client</Button>
        </div>
      ) : (
        <MediaFlow key={activeClientId} clientId={activeClientId} initialStep={initialStep} StepTwo={ChooseWhereStep} />
      )}
    </div>
  );
}
