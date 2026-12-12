"use client";

import { useQuery } from "@tanstack/react-query";
import { publishingApi } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PlatformConnectionCard, PlatformConnectionCardSkeleton } from "@/components/publishing/PlatformConnectionCard";
import { SkipLink } from "./SkipLink";

interface Props {
  clientId: string;
  oauthError?: string | null;
  onContinue: () => void;
  /** When given, a "Finish later" action renders here; the onboarding flow draws its own. */
  onSkip?: () => void;
  /** Campaign context for post-onboarding navigation (persisted through OAuth round-trip). */
  campaignId?: string | null;
  campaignJobId?: string | null;
}

const ONBOARDING_PLATFORMS = ["wordpress", "x", "linkedin", "webflow"] as const;

export function OnboardingPlatformStep({ clientId, oauthError, onContinue, onSkip, campaignId, campaignJobId }: Props) {
  const { data: connections, isLoading, isError } = useQuery({
    queryKey: ["platform-connections", clientId],
    queryFn: () => publishingApi.listConnections(clientId),
    staleTime: 15_000,
  });

  const hasConnection = (connections?.items ?? []).some((c) => c.connected);

  const platformItems = isLoading
    ? null
    : ONBOARDING_PLATFORMS.map((p) => {
        const found = connections?.items?.find((c) => c.platform === p);
        return found ?? { platform: p, connected: false };
      });

  if (isError) {
    return (
      <div>
        <InlineAlert tone="danger">The connections did not load. Refresh the page to try again.</InlineAlert>
        {onSkip && <SkipLink onClick={onSkip}>Finish later</SkipLink>}
      </div>
    );
  }

  return (
    <div>
      {oauthError && (
        <InlineAlert tone="danger" className="mb-4">
          {oauthError}
        </InlineAlert>
      )}

      <div className="space-y-4">
        {isLoading
          ? ONBOARDING_PLATFORMS.map((p) => <PlatformConnectionCardSkeleton key={p} />)
          : platformItems!.map((connection) => (
              // Event delegation: intercepts OAuth <a> clicks to inject return_to and save clientId
              <div
                key={connection.platform}
                onClick={(e) => {
                  const anchor = (e.target as HTMLElement).closest("a[href^='/api/auth/']");
                  if (!anchor) return;
                  e.preventDefault();
                  try {
                    sessionStorage.setItem("onboarding_client_id", clientId);
                    // Persist campaign context so the OAuth return can redirect to the campaign page
                    if (campaignId) sessionStorage.setItem("onboarding_campaign_id", campaignId);
                    if (campaignJobId) sessionStorage.setItem("onboarding_job_id", campaignJobId);
                  } catch {
                    // storage unavailable — OAuth return detection won't work; user restarts from step 1
                  }
                  const href = (anchor as HTMLAnchorElement).href;
                  const url = new URL(href);
                  url.searchParams.set("return_to", "onboarding");
                  window.location.href = url.toString();
                }}
              >
                <PlatformConnectionCard
                  clientId={clientId}
                  connection={connection}
                  linkedinOrgPostingEnabled={connections?.linkedin_org_posting_enabled}
                />
              </div>
            ))}
      </div>

      {hasConnection && (
        <Button type="button" onClick={onContinue} className="w-full justify-center mt-6">
          Continue
        </Button>
      )}

      {onSkip && <SkipLink onClick={onSkip}>Finish later</SkipLink>}
    </div>
  );
}
