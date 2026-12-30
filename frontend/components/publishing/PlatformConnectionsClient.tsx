"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { publishingApi, clientsApi, APIError } from "@/lib/api";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonGroup } from "@/components/ui/Skeleton";
import { useUIStore } from "@/lib/stores/useUIStore";
import { PlatformConnectionCard, PlatformConnectionCardSkeleton } from "./PlatformConnectionCard";
import { YouTubeAudienceDialog } from "./YouTubeAudienceDialog";
import { DeliveryTokensCard } from "./DeliveryTokensCard";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { connectionDisplayStatus, META_PLATFORMS } from "@/lib/connectionCard";
import { campaignPath, mediaReturnPath, parseCampaignId, type OAuthReturnTo } from "@/lib/oauthState";
import {
  parseYouTubeSetup,
  YOUTUBE_CANNOT_UPLOAD,
  YOUTUBE_CANNOT_UPLOAD_CHANGED,
  YOUTUBE_CONNECTED,
  YOUTUBE_SETUP_PARAM,
  type YouTubeQuestion,
} from "@/lib/youtube";
import type { PlatformConnectionStatus } from "@/lib/types";

type MetaPageOption = {
  id: string;
  name: string;
  has_instagram: boolean;
  instagram_username: string | null;
};

type MetaPageOptions = {
  clientId: string;
  pages: MetaPageOption[];
};

interface Props {
  clientId: string;
  /** Full-page navigation after the Meta page choice; injected in tests. */
  navigate?: (url: string) => void;
  /**
   * Where the visit started: "media" ("Post my media" step 2) or "campaign" (a
   * Campaign page, with `campaignId`). Sign-ins started here go back there;
   * without either they come back to the Client's Connections tab.
   */
  returnTo?: OAuthReturnTo;
  /** The Campaign a "campaign" return goes back to (a UUID). */
  campaignId?: string;
  /** Inside the Client page's Connections tab: the tab names the area, so no page heading here. */
  embedded?: boolean;
}

/** Card order: the social platforms (Meta together), then the sites. */
const ALL_PLATFORMS: ReadonlyArray<PlatformConnectionStatus["platform"]> = [
  "linkedin",
  "x",
  "instagram",
  "facebook_page",
  "threads",
  "youtube",
  "wordpress",
  "webflow",
  "github_pages",
];

/** The OAuth values a return carries in the URL; cleared once their toast shows. */
const OAUTH_RESULT_PARAMS = ["success", "error"] as const;

const META_PUBLISHING_ENABLED =
  process.env.NEXT_PUBLIC_META_PUBLISHING_ENABLED === "true";

export function PlatformConnectionsClient({
  clientId,
  returnTo,
  campaignId,
  embedded = false,
  navigate = (url) => window.location.assign(url),
}: Props) {
  const mediaReturn = returnTo === "media";
  const returnCampaignId = returnTo === "campaign" ? parseCampaignId(campaignId) : undefined;
  // Sign-ins return where the visit started, else to this Client's Connections tab.
  const oauthReturnTo: OAuthReturnTo = mediaReturn ? "media" : returnCampaignId ? "campaign" : "connections";
  const addToast = useUIStore((s) => s.addToast);
  const handledRef = useRef(false);
  const queryClient = useQueryClient();
  const [metaBetaUnlocked, setMetaBetaUnlocked] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    return localStorage.getItem("meta_beta") === "1";
  });
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerPages, setPickerPages] = useState<MetaPageOption[]>([]);
  const [selectedPageId, setSelectedPageId] = useState<string | null>(null);
  const [pickerError, setPickerError] = useState<string | null>(null);
  const [pickerLoading, setPickerLoading] = useState(false);
  // A channel was just connected and has no "made for kids" answer yet.
  const [youtubeSetup, setYoutubeSetup] = useState<YouTubeQuestion | null>(null);
  const [askingAudience, setAskingAudience] = useState(false);
  const youtubeSetupDoneRef = useRef(false);
  const youtubeTitleRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (handledRef.current) return;
    // Read params imperatively -- avoids creating a reactive useSearchParams subscription
    // that would cause the page to re-subscribe to URL changes and trigger RSC re-renders.
    const params = new URLSearchParams(window.location.search);
    const picker = params.get("meta_picker");
    if (picker === "1") {
      handledRef.current = true;
      const raw = document.cookie
        .split("; ")
        .find((c) => c.startsWith("meta_page_options="))
        ?.split("=")
        .slice(1)
        .join("=");
      if (raw) {
        try {
          const opts = JSON.parse(decodeURIComponent(raw)) as MetaPageOptions;
          if (opts.pages && opts.pages.length > 0) {
            setPickerPages(opts.pages);
            setPickerOpen(true);
            return;
          }
        } catch {
          // fall through to error
        }
      }
      addToast("Meta connection failed. Try connecting again.", "error");
      clearUrlParams(["meta_picker"]);
      return;
    }
    const setup = parseYouTubeSetup(params.get(YOUTUBE_SETUP_PARAM));
    if (setup) {
      handledRef.current = true;
      if (setup === "no_upload" || setup === "no_upload_changed") {
        const message = setup === "no_upload" ? YOUTUBE_CANNOT_UPLOAD : YOUTUBE_CANNOT_UPLOAD_CHANGED;
        addToast(message, "info", { duration: null });
        clearUrlParams([YOUTUBE_SETUP_PARAM]);
      } else {
        setYoutubeSetup(setup);
      }
      return;
    }
    const success = params.get("success");
    const error = params.get("error");
    if (!success && !error) return;
    handledRef.current = true;
    if (success) {
      const message =
        success === "x" ? "Connected to X." :
        success === "linkedin" ? "Connected to LinkedIn." :
        success === "wordpress-com" ? "WordPress.com connected." :
        success === "github" ? "GitHub connected. Choose a repository to publish to." :
        success === "github-kept" ? "GitHub connected. Posts go to the same repository as before." :
        success === "meta" ? "Meta platforms connected." :
        success === "threads" ? "Threads connected." :
        success === "youtube" ? YOUTUBE_CONNECTED :
        `Connected to ${success}.`;
      addToast(message, "success");
    }
    if (error) {
      let message = error;
      try {
        message = decodeURIComponent(error);
      } catch {
        // Already decoded by URLSearchParams; a stray "%" stays as it is.
      }
      addToast(message, "error");
    }
    // The toast has shown: drop the OAuth values (keeping every other param) so
    // a reload does not show it again.
    clearUrlParams(OAUTH_RESULT_PARAMS);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Replaces the URL without the given params, keeping the rest. */
  function clearUrlParams(names: readonly string[]) {
    const url = new URL(window.location.href);
    let changed = false;
    for (const name of names) {
      if (url.searchParams.has(name)) {
        url.searchParams.delete(name);
        changed = true;
      }
    }
    if (!changed) return;
    const query = url.searchParams.toString();
    // history.replaceState, not router.replace: the router would refetch the
    // server components for the new URL, which is the known Turbopack re-render
    // loop on these pages. Only the address bar needs to change.
    window.history.replaceState(window.history.state, "", `${url.pathname}${query ? `?${query}` : ""}${url.hash}`);
  }

  async function handlePickerConfirm() {
    if (!selectedPageId) return;
    setPickerLoading(true);
    setPickerError(null);
    try {
      await publishingApi.selectMetaPage(clientId, selectedPageId);
      document.cookie = "meta_page_options=; max-age=0; path=/";
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      setPickerOpen(false);
      addToast("Meta platforms connected.", "success");
      // Started from "Post my media" or a Campaign page: go back there.
      if (mediaReturn) navigate(mediaReturnPath(clientId, "meta"));
      else if (returnCampaignId) navigate(campaignPath(returnCampaignId, "meta"));
      else clearUrlParams(["meta_picker"]);
    } catch (err: unknown) {
      // Only the server's own message is shown; anything else (a network
      // failure, a bug) gets copy that names the fix.
      const msg =
        err instanceof APIError && err.message
          ? err.message
          : "We could not connect this page. Try again.";
      setPickerError(msg);
    } finally {
      setPickerLoading(false);
    }
  }

  function handlePickerCancel() {
    document.cookie = "meta_page_options=; max-age=0; path=/";
    clearUrlParams(["meta_picker"]);
    setPickerOpen(false);
    setPickerPages([]);
    setSelectedPageId(null);
    setPickerError(null);
  }

  const { data: client } = useQuery({
    queryKey: ["client", clientId],
    queryFn: () => clientsApi.get(clientId),
    staleTime: 5 * 60_000,
    // Only the page heading reads the name.
    enabled: !embedded,
  });

  const { data: connections, isLoading, isError } = useQuery({
    queryKey: ["platform-connections", clientId],
    queryFn: () => publishingApi.listConnections(clientId),
    staleTime: 30_000,
  });

  const items = connections?.items ?? [];
  const youtube = items.find((c) => c.platform === "youtube");
  const canAskAudience =
    youtubeSetup !== null && youtube !== undefined && connectionDisplayStatus(youtube) === "connected";
  // Once open, the question stays until the person ends it, also when the list
  // now names another channel that has an answer.
  if (canAskAudience && youtube.made_for_kids == null && !askingAudience) setAskingAudience(true);
  const askAudience = canAskAudience && askingAudience;
  // The channel is connected, but the question cannot be asked (the list did
  // not load) or is answered already: the visit goes on without it.
  const skipAudience = youtubeSetup !== null && !askAudience && (isError || connections !== undefined);

  /** After the question, however it ended: on to where the visit started, or stay here. */
  function finishYouTubeSetup() {
    if (youtubeSetupDoneRef.current) return;
    youtubeSetupDoneRef.current = true;
    // Cleared first, so going back to this page does not ask again.
    clearUrlParams([YOUTUBE_SETUP_PARAM]);
    setYoutubeSetup(null);
    // Disconnected meanwhile, in another tab: nothing was connected, so there is nothing to say or go on with.
    if (connections && !youtube?.connected) return;
    if (mediaReturn) navigate(mediaReturnPath(clientId, "youtube"));
    else if (returnCampaignId) navigate(campaignPath(returnCampaignId, "youtube"));
    else addToast(YOUTUBE_CONNECTED, "success");
  }

  useEffect(() => {
    // Runs once, when the list answers or fails; there is no event to do this in.
    if (skipAudience) finishYouTubeSetup();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skipAudience]);

  const linkedinOrgPostingEnabled = connections?.linkedin_org_posting_enabled ?? false;

  const metaEffectivelyEnabled =
    META_PUBLISHING_ENABLED ||
    metaBetaUnlocked ||
    items.some((c) => META_PLATFORMS.has(c.platform) && c.connected);
  const metaLocked = !metaEffectivelyEnabled;
  const showBetaBadge = !META_PUBLISHING_ENABLED && metaEffectivelyEnabled;

  function handleMetaUnlock() {
    localStorage.setItem("meta_beta", "1");
    setMetaBetaUnlocked(true);
    addToast("Meta platforms unlocked.", "success");
  }

  // One card per platform, in a fixed order; a platform the list leaves out
  // shows as not connected.
  const cards: PlatformConnectionStatus[] = ALL_PLATFORMS.map(
    (platform) => items.find((c) => c.platform === platform) ?? { platform, connected: false },
  );
  const lastMetaIndex = cards.map((c) => META_PLATFORMS.has(c.platform)).lastIndexOf(true);
  const anyMetaUnconnected = cards.some((c) => META_PLATFORMS.has(c.platform) && !c.connected);

  const back = mediaReturn
    ? { href: mediaReturnPath(clientId), label: "Back to Post my media" }
    : returnCampaignId
      ? { href: campaignPath(returnCampaignId), label: "Back to Campaign" }
      : undefined;

  return (
    <>
      {!embedded && <PageHeader title="Connections" subtitle={client?.name || undefined} back={back} />}

      {isLoading ? (
        <SkeletonGroup label="Connections" className="space-y-4">
          {ALL_PLATFORMS.map((p) => (
            <PlatformConnectionCardSkeleton key={p} />
          ))}
        </SkeletonGroup>
      ) : (
        <div className="space-y-4">
          {cards.map((connection, index) => (
            <div key={connection.platform} className="space-y-4">
              <PlatformConnectionCard
                clientId={clientId}
                connection={connection}
                oauthReturnTo={oauthReturnTo}
                campaignId={returnCampaignId}
                linkedinOrgPostingEnabled={linkedinOrgPostingEnabled}
                metaLocked={metaLocked}
                showBetaBadge={showBetaBadge}
                youtubeAvailable={connections?.youtube_available ?? false}
                titleRef={connection.platform === "youtube" ? youtubeTitleRef : undefined}
              />
              {index === lastMetaIndex && metaLocked && anyMetaUnconnected && (
                <MetaBetaNotice onUnlock={handleMetaUnlock} />
              )}
            </div>
          ))}

          <DeliveryTokensCard clientId={clientId} />
        </div>
      )}

      {youtube && (
        <YouTubeAudienceDialog
          isOpen={askAudience}
          clientId={clientId}
          connection={youtube}
          channelChanged={youtubeSetup === "changed"}
          onDone={finishYouTubeSetup}
          triggerRef={youtubeTitleRef}
          returnFocus={!mediaReturn && !returnCampaignId}
        />
      )}

      <Modal
        isOpen={pickerOpen}
        onClose={handlePickerCancel}
        title="Select Facebook Page"
        titleId="meta-page-picker-title"
        descriptionId="meta-page-picker-desc"
      >
        <p
          id="meta-page-picker-desc"
          className="text-sm text-graphite mb-4"
        >
          Choose which page PersonPress should publish to.
        </p>

        <ChoiceGroup
          label="Facebook Page"
          layout="cards"
          options={pickerPages.map((page) => ({
            value: page.id,
            label: page.name,
            hint: !page.has_instagram
              ? "No linked Instagram Business Account"
              : page.instagram_username
                ? `Linked Instagram: @${page.instagram_username}`
                : "Linked Instagram account",
            icon: (
              <>
                <PlatformIcon platform="facebook_page" className="size-4 text-graphite" color="mono" />
                {page.has_instagram && (
                  <PlatformIcon platform="instagram" className="size-4 text-graphite" color="mono" />
                )}
              </>
            ),
          }))}
          value={selectedPageId}
          onChange={setSelectedPageId}
        />

        {pickerError && (
          <InlineAlert tone="danger" className="mt-2">
            {pickerError}
          </InlineAlert>
        )}

        <div data-modal-actions className="flex gap-3 mt-4">
          <Button variant="secondary" onClick={handlePickerCancel}>
            Cancel
          </Button>
          <Button
            onClick={handlePickerConfirm}
            disabled={!selectedPageId}
            loading={pickerLoading}
            loadingLabel="Connecting"
          >
            Confirm
          </Button>
        </div>
      </Modal>
    </>
  );
}

// ── Meta beta notice ──────────────────────────────────────────────────────────

/** While Meta publishing is in beta: unlock it here, or ask for access. */
function MetaBetaNotice({ onUnlock }: { onUnlock: () => void }) {
  return (
    <Card as="section" tone="sunken" aria-label="Instagram, Facebook and Threads beta" className="md:p-5">
      <div className="flex items-start justify-between gap-4 max-md:flex-col max-md:items-stretch">
        <p className="text-sm text-graphite">
          Instagram, Facebook and Threads are in beta. Invited testers can connect them now.
        </p>
        <div className="flex shrink-0 items-center gap-3 max-md:flex-col max-md:items-stretch">
          <Button variant="secondary" size="sm" onClick={onUnlock} className="max-md:justify-center">
            I&apos;m a beta tester
          </Button>
          <a
            href="mailto:support@personnapress.com?subject=Beta%20access%20request%2C%20PersonPress"
            className="text-xs text-graphite underline underline-offset-2 hover:text-ink max-md:inline-flex max-md:min-h-[44px] max-md:items-center max-md:justify-center"
          >
            Request early access
          </a>
        </div>
      </div>
    </Card>
  );
}
