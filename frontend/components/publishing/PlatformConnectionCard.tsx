"use client";

import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { flushSync } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Building2, ExternalLink, Loader2, Sparkles, User } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Disclosure } from "@/components/ui/Disclosure";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Skeleton } from "@/components/ui/Skeleton";
import { GitHubConnect } from "@/components/publishing/GitHubConnect";
import { ConnectionCardShell, OAuthLinkButton } from "@/components/publishing/ConnectionCardShell";
import { NewTabLink, YouTubeAudienceInline } from "@/components/publishing/YouTubeAudienceDialog";
import { APIError, publishingApi } from "@/lib/api";
import {
  connectionAccountLine,
  connectionDisplayStatus,
  disconnectConsequences,
  missingPermissionLine,
  expiryWarningDate,
  platformLabel,
  reconnectReasonLine,
} from "@/lib/connectionCard";
import { oauthStartHref, type OAuthReturnTo } from "@/lib/oauthState";
import { useUIStore } from "@/lib/stores/useUIStore";
import {
  GOOGLE_PERMISSIONS_URL,
  YOUTUBE_NOT_AVAILABLE,
  YOUTUBE_NOT_CONFIRMED,
  YOUTUBE_REVIEW_PENDING,
  YOUTUBE_TERMS_URL,
  YOUTUBE_TICK_BOTH,
} from "@/lib/youtube";
import type { LinkedInOrg, PlatformConnectionStatus, ConnectionCreatePayload } from "@/lib/types";

interface Props {
  clientId: string;
  connection: PlatformConnectionStatus;
  /** Where a sign-in started here returns to ("media", "connections" or "campaign"). */
  oauthReturnTo?: OAuthReturnTo;
  /** The Campaign a "campaign" return goes back to. */
  campaignId?: string;
  /**
   * The backend's LINKEDIN_ORG_POSTING_ENABLED. Company Page posting is offered
   * only when this and NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED are both on;
   * a missing value counts as off.
   */
  linkedinOrgPostingEnabled?: boolean;
  /** Meta publishing is in beta and this user has not unlocked it. */
  metaLocked?: boolean;
  /** Marks the Meta cards "Beta". */
  showBetaBadge?: boolean;
  /** The server has the keys for connecting YouTube. Without them the YouTube card offers no sign-in. */
  youtubeAvailable?: boolean;
  /** The YouTube card's heading, which takes the focus when no button can. */
  titleRef?: RefObject<HTMLHeadingElement | null>;
}

const LINKEDIN_PERSONAL_OPTION: ChoiceOption<"personal" | "organization"> = {
  value: "personal",
  label: "Personal Account",
  hint: "Your LinkedIn profile",
  icon: User,
};
const LINKEDIN_ORG_OPTION: ChoiceOption<"personal" | "organization"> = {
  value: "organization",
  label: "Company Page",
  hint: "A LinkedIn Page you admin",
  icon: Building2,
};

/** The OAuth start route for a platform, or null when it has none. */
function signInProvider(connection: PlatformConnectionStatus, youtubeAvailable: boolean): string | null {
  switch (connection.platform) {
    case "x":
    case "linkedin":
    case "threads":
      return connection.platform;
    case "youtube":
      return youtubeAvailable ? "youtube" : null;
    case "instagram":
    case "facebook_page":
      return "meta";
    case "wordpress":
      return connection.connected_via === "wordpress-com" ? "wordpress-com" : null;
    default:
      return null;
  }
}

export function PlatformConnectionCard({
  clientId,
  connection,
  oauthReturnTo,
  campaignId,
  linkedinOrgPostingEnabled,
  metaLocked = false,
  showBetaBadge = false,
  youtubeAvailable = false,
  titleRef,
}: Props) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);
  const [showForm, setShowForm] = useState(false);
  const [showDisconnect, setShowDisconnect] = useState(false);
  const [loading, setLoading] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [wpType, setWpType] = useState<null | "self-hosted" | "wordpress-com">(null);

  // WordPress form state
  const [wpSiteUrl, setWpSiteUrl] = useState("");
  const [wpUsername, setWpUsername] = useState("");
  const [wpPassword, setWpPassword] = useState("");

  // Webflow form state
  const [wfToken, setWfToken] = useState("");
  const [wfCollections, setWfCollections] = useState<{ id: string; name: string }[] | null>(null);
  const [wfCollectionId, setWfCollectionId] = useState("");
  const [wfCollectionFetchFailed, setWfCollectionFetchFailed] = useState(false);
  const [wfValidating, setWfValidating] = useState(false);

  // LinkedIn target picker state
  const [showTargetPicker, setShowTargetPicker] = useState(false);
  const [pickerTarget, setPickerTarget] = useState<"personal" | "organization">("personal");
  const [orgs, setOrgs] = useState<LinkedInOrg[] | null>(null);
  const [orgsLoading, setOrgsLoading] = useState(false);
  const [orgsError, setOrgsError] = useState<string | null>(null);
  const [selectedOrgId, setSelectedOrgId] = useState<string>("");
  const [selectedOrgName, setSelectedOrgName] = useState<string>("");
  const [savingTarget, setSavingTarget] = useState(false);
  const [targetError, setTargetError] = useState<string | null>(null);
  const [disconnectError, setDisconnectError] = useState<string | null>(null);

  const disconnectTriggerRef = useRef<HTMLButtonElement>(null);

  // YouTube: the "made for kids" question on the card, and where the focus goes
  // when the Disconnect dialog closes (its button is gone once it worked).
  const [showAudience, setShowAudience] = useState(false);
  const [savingAudience, setSavingAudience] = useState(false);
  const audienceId = useId();
  const audienceButtonRef = useRef<HTMLButtonElement>(null);
  const ownTitleRef = useRef<HTMLHeadingElement>(null);
  const youtubeTitleRef = titleRef ?? ownTitleRef;
  const youtubeFocusRef = useRef<HTMLElement>(null);

  const label = platformLabel(connection.platform);
  const isGitHub = connection.platform === "github_pages";
  const isLinkedIn = connection.platform === "linkedin";
  const isYouTube = connection.platform === "youtube";
  const isMetaShared = connection.platform === "instagram" || connection.platform === "facebook_page";
  const isMeta = isMetaShared || connection.platform === "threads";

  if (isGitHub) {
    return <GitHubConnect clientId={clientId} connection={connection} />;
  }

  const status = connectionDisplayStatus(connection);
  const needsReconnect = status === "reconnect_needed" || status === "missing_permission";
  const provider = signInProvider(connection, youtubeAvailable);
  const startHref = (p: string) => oauthStartHref(p, clientId, oauthReturnTo, campaignId);

  // Company Page posting needs the organisation scopes in the sign-in (build
  // flag) and the backend to post with them (response flag).
  const orgPostingAvailable =
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED === "true" && linkedinOrgPostingEnabled === true;
  const postsToCompanyPage = connection.linkedin_target === "organization";
  const targetOptions = orgPostingAvailable
    ? [LINKEDIN_PERSONAL_OPTION, LINKEDIN_ORG_OPTION]
    : [LINKEDIN_PERSONAL_OPTION];

  function handleCancel() {
    setShowForm(false);
    setWpType(null);
    setError(null);
    setWpSiteUrl("");
    setWpUsername("");
    setWpPassword("");
    setWfToken("");
    setWfCollections(null);
    setWfCollectionId("");
    setWfCollectionFetchFailed(false);
  }

  function openForm() {
    setError(null);
    // Reconnecting a self-hosted WordPress site goes straight to its fields.
    if (connection.platform === "wordpress" && connection.connected) setWpType("self-hosted");
    setShowForm(true);
  }

  async function handleConnect() {
    setError(null);
    setLoading(true);
    try {
      let payload: ConnectionCreatePayload;
      if (connection.platform === "wordpress") {
        payload = { platform: "wordpress", site_url: wpSiteUrl, credential: wpPassword, username: wpUsername };
      } else {
        payload = { platform: "webflow", token: wfToken, collection_id: wfCollectionId };
      }
      await publishingApi.createConnection(clientId, payload);
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      setShowForm(false);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Connection failed.";
      setError(msg);
    } finally {
      setLoading(false);
    }
  }

  async function handleValidateWebflowToken() {
    setWfCollectionFetchFailed(false);
    setWfCollections(null);
    setWfValidating(true);
    setError(null);
    try {
      const result = await publishingApi.getWebflowCollections(clientId, wfToken);
      setWfCollections(result.collections);
      if (result.collections.length > 0) {
        setWfCollectionId(result.collections[0].id);
      }
    } catch {
      setWfCollectionFetchFailed(true);
    } finally {
      setWfValidating(false);
    }
  }

  function handleOpenTargetPicker() {
    setPickerTarget(postsToCompanyPage && orgPostingAvailable ? "organization" : "personal");
    setSelectedOrgId("");
    setSelectedOrgName("");
    setOrgs(null);
    setOrgsError(null);
    setTargetError(null);
    setShowTargetPicker(true);
  }

  function handleCancelPicker() {
    setShowTargetPicker(false);
    setOrgs(null);
    setOrgsError(null);
    setTargetError(null);
  }

  async function handleSelectCompanyPage() {
    setPickerTarget("organization");
    if (orgs === null && !orgsLoading) {
      setOrgsLoading(true);
      setOrgsError(null);
      try {
        const result = await publishingApi.getLinkedInOrganizations(clientId);
        setOrgs(result.organizations);
        if (result.organizations.length > 0) {
          setSelectedOrgId(result.organizations[0].id);
          setSelectedOrgName(result.organizations[0].name);
        }
      } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : "Failed to load pages.";
        if (msg === "token_insufficient_scope" || (e as { code?: string })?.code === "token_insufficient_scope") {
          setOrgsError("token_insufficient_scope");
        } else {
          setOrgsError(msg);
        }
      } finally {
        setOrgsLoading(false);
      }
    }
  }

  async function handleSaveTarget() {
    setSavingTarget(true);
    setTargetError(null);
    try {
      if (pickerTarget === "organization") {
        await publishingApi.updateLinkedInTarget(clientId, {
          target: "organization",
          org_id: selectedOrgId,
          org_name: selectedOrgName,
        });
      } else {
        await publishingApi.updateLinkedInTarget(clientId, { target: "personal" });
      }
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      setShowTargetPicker(false);
    } catch (e: unknown) {
      setTargetError(e instanceof Error ? e.message : "Failed to save target.");
    } finally {
      setSavingTarget(false);
    }
  }

  function openDisconnect() {
    setDisconnectError(null);
    youtubeFocusRef.current = disconnectTriggerRef.current;
    setShowDisconnect(true);
  }

  function closeDisconnect() {
    setShowDisconnect(false);
    setDisconnectError(null);
  }

  function closeAudience() {
    // Drawn at once: the button was disabled while the answer was saved, and could not take the focus.
    flushSync(() => {
      setSavingAudience(false);
      setShowAudience(false);
    });
    audienceButtonRef.current?.focus();
  }

  async function handleDisconnect() {
    setDisconnecting(true);
    setDisconnectError(null);
    const platformToDelete = connection.connected_via === "wordpress-com"
      ? "wordpress-com"
      : connection.platform;
    let googleConfirmed = true;
    try {
      if (isYouTube) googleConfirmed = (await publishingApi.disconnectYouTube(clientId)).google !== "not_confirmed";
      else await publishingApi.deleteConnection(clientId, platformToDelete);
    } catch (e: unknown) {
      // Not found: somebody disconnected YouTube already, so what was asked is done.
      if (!(isYouTube && e instanceof APIError && e.status === 404)) {
        setDisconnectError(
          !isYouTube && e instanceof Error && e.message ? e.message : "Could not disconnect. Try again.",
        );
        setDisconnecting(false);
        return;
      }
    }
    if (isYouTube) {
      youtubeFocusRef.current = youtubeTitleRef.current;
      setShowAudience(false);
    }
    if (!googleConfirmed) {
      addToast(YOUTUBE_NOT_CONFIRMED, "info", {
        duration: null,
        action: { label: "Open Google account", href: GOOGLE_PERMISSIONS_URL },
      });
    }
    // The disconnect happened: a failed refresh of the list must not report it as failed.
    setDisconnecting(false);
    setShowDisconnect(false);
    void queryClient
      .invalidateQueries({ queryKey: ["platform-connections", clientId] })
      .catch(() => {});
  }

  // A healthy sign-in that ends within two weeks gets a warning and a quiet
  // way to reconnect early.
  const expiresOn = status === "connected" ? expiryWarningDate(connection.token_expires_at) : null;

  // ── The one primary action ────────────────────────────────────────────────
  let primaryAction: ReactNode = null;
  if (isYouTube && !provider) {
    // No keys on the server: nothing to start.
  } else if (needsReconnect || expiresOn) {
    const variant = needsReconnect ? "primary" : "secondary";
    primaryAction = provider ? (
      <OAuthLinkButton href={startHref(provider)} variant={variant}>
        Reconnect {label}
      </OAuthLinkButton>
    ) : (
      <Button variant={variant} size="sm" onClick={openForm} className="max-md:w-full max-md:justify-center">
        Reconnect {label}
      </Button>
    );
  } else if (!connection.connected) {
    if (isMeta) {
      if (!metaLocked) {
        primaryAction = isMetaShared ? (
          <OAuthLinkButton href={startHref("meta")}>Connect Facebook and Instagram</OAuthLinkButton>
        ) : (
          <OAuthLinkButton href={startHref("threads")}>Connect Threads</OAuthLinkButton>
        );
      }
    } else if (provider) {
      primaryAction = <OAuthLinkButton href={startHref(provider)}>Connect {label}</OAuthLinkButton>;
    } else {
      primaryAction = (
        <Button
          variant="secondary"
          size="sm"
          onClick={openForm}
          aria-expanded={showForm}
          className="max-md:w-full max-md:justify-center"
        >
          Connect {label}
        </Button>
      );
    }
  }

  // ── Plain lines under the title ───────────────────────────────────────────
  const details: ReactNode[] = [];
  // The channel is a line of its own: the heading stays "YouTube".
  if (isYouTube && connection.connected) {
    details.push(
      <p key="channel" className="text-ink [overflow-wrap:anywhere]">
        {connectionAccountLine(connection)}
      </p>,
    );
  }
  if (isYouTube && !provider) {
    if (!connection.connected) details.push(<p key="unavailable">{YOUTUBE_NOT_AVAILABLE}</p>);
    else if (needsReconnect) details.push(<p key="unavailable">Reconnecting YouTube is not available right now.</p>);
  } else if (status === "reconnect_needed") {
    details.push(<p key="health">{reconnectReasonLine(connection.reconnect_reason, label)}</p>);
  } else if (status === "missing_permission") {
    details.push(
      <p key="health">
        {missingPermissionLine(connection.missing_permissions)} Reconnect {label} to allow it.
      </p>,
    );
  }
  if (expiresOn) {
    details.push(
      <p key="expiry">
        The sign-in expires on {expiresOn}. Reconnect {label} before then.
      </p>,
    );
  }
  // A Company Page target while Company Page posting is off: one message, and
  // the way back to the profile. No other Company Page lines.
  const stuckOnCompanyPage = isLinkedIn && connection.connected && postsToCompanyPage && !orgPostingAvailable;
  if (isLinkedIn && connection.connected && (orgPostingAvailable || postsToCompanyPage)) {
    details.push(
      <p key="target">
        {stuckOnCompanyPage
          ? "Posting to a Company Page is not available yet. Posts go nowhere until you switch to your profile."
          : postsToCompanyPage
            ? "Posts to the Company Page."
            : "Posts to your profile."}{" "}
        <button
          type="button"
          onClick={handleOpenTargetPicker}
          aria-expanded={showTargetPicker}
          className="max-md:relative max-md:after:absolute max-md:after:content-[''] max-md:after:inset-x-0 max-md:after:-inset-y-[14px] text-ink underline underline-offset-2 hover:no-underline"
        >
          Change where it posts
        </button>
      </p>,
    );
  }
  if (isLinkedIn && connection.connected && orgPostingAvailable && connection.linkedin_org_capable === false && !needsReconnect) {
    details.push(
      <p key="org-nudge" className="flex items-start gap-1.5">
        <Sparkles className="size-3.5 shrink-0 mt-1 text-success" aria-hidden="true" />
        <span className="text-pretty">
          New: publish to a Company Page you manage.{" "}
          <a
            href={startHref("linkedin")}
            className="inline-flex items-center gap-1 max-md:relative max-md:after:absolute max-md:after:content-[''] max-md:after:inset-x-0 max-md:after:-inset-y-[14px] text-ink underline underline-offset-2 hover:no-underline"
          >
            Reconnect to enable.
            <ExternalLink className="size-3 shrink-0" aria-hidden="true" />
          </a>
        </span>
      </p>,
    );
  }
  if (isLinkedIn && !orgPostingAvailable && !stuckOnCompanyPage) {
    details.push(<p key="org-unavailable">Posting to a Company Page is not available yet.</p>);
  }
  const showsAudience = isYouTube && status === "connected" && !!provider;
  if (showsAudience) {
    const answer = connection.made_for_kids;
    details.push(
      <p key="audience">
        {answer == null
          ? "Made for kids: not answered. Each YouTube post will ask."
          : `Made for kids: ${answer ? "Yes" : "No"}.`}{" "}
        <button
          ref={audienceButtonRef}
          type="button"
          onClick={() => setShowAudience((open) => !open)}
          disabled={savingAudience}
          aria-expanded={showAudience}
          aria-controls={showAudience ? audienceId : undefined}
          className="max-md:relative max-md:after:absolute max-md:after:content-[''] max-md:after:inset-x-0 max-md:after:-inset-y-[14px] text-ink underline underline-offset-2 hover:no-underline disabled:cursor-not-allowed disabled:opacity-40"
        >
          {answer == null ? "Answer now" : "Change"}
        </button>
      </p>,
    );
  } else if (isYouTube && provider) {
    if (!connection.connected) details.push(<p key="purpose">Post Shorts to a YouTube channel.</p>);
    if (status !== "reconnect_needed") details.push(<p key="tick">{YOUTUBE_TICK_BOTH}</p>);
    if (YOUTUBE_REVIEW_PENDING) {
      details.push(
        <Disclosure
          key="warning"
          label="Google may show a warning first"
          buttonClassName="px-0"
          panelClassName="pb-2 text-pretty"
        >
          Google is still reviewing PersonPress. Until that is done, Google may say it has not verified this app. To go
          on, choose Advanced, then the link to PersonPress. If you did not start from this page, close Google&apos;s
          page instead.
        </Disclosure>,
      );
    }
    // On small screens each link is a 44px box of its own: extended tap areas
    // of two links on neighbouring lines would overlap.
    details.push(
      <p key="legal" className="text-xs">
        By connecting, you agree to the{" "}
        <NewTabLink href={YOUTUBE_TERMS_URL} className="max-md:inline-flex max-md:min-h-11 max-md:items-center">
          YouTube Terms of Service
        </NewTabLink>
        . Our{" "}
        <NewTabLink href="/privacy#youtube" className="max-md:inline-flex max-md:min-h-11 max-md:items-center">
          Privacy Policy
        </NewTabLink>{" "}
        says what we store.
      </p>,
    );
  }
  if (isMeta && !connection.connected) {
    if (isMetaShared) {
      details.push(
        <p key="meta-shared">
          Instagram and Facebook share one sign-in. Connect Facebook and Instagram once for both.
        </p>,
      );
    }
    if (metaLocked) {
      details.push(<p key="meta-beta">Available to invited beta testers.</p>);
    } else if (isMetaShared) {
      details.push(
        <p key="meta-steps">You choose the Business Portfolio, Pages and Instagram accounts to connect.</p>,
      );
    }
  }

  return (
    <>
      <ConnectionCardShell
        platform={connection.platform}
        label={label}
        title={isYouTube ? label : connectionAccountLine(connection)}
        titleRef={isYouTube ? youtubeTitleRef : undefined}
        status={status}
        badge={
          isMeta && showBetaBadge ? (
            <span className="inline-flex h-[22px] items-center rounded-[2px] border border-border px-2 text-label text-ink">
              Beta
            </span>
          ) : undefined
        }
        details={details.length > 0 ? details : undefined}
        primaryAction={primaryAction}
        onDisconnect={connection.connected ? openDisconnect : undefined}
        disconnectRef={disconnectTriggerRef}
      >
        {showTargetPicker && isLinkedIn && (
          <div className="border-t border-border mt-4 pt-4 space-y-3">
            <ChoiceGroup
              label="Where LinkedIn posts go"
              layout="cards"
              options={targetOptions}
              value={pickerTarget}
              onChange={(target) => {
                // Choosing Company Page loads the Pages; passing over it with
                // the arrow keys does not. Nothing saves until "Save".
                if (target === "organization") void handleSelectCompanyPage();
                else setPickerTarget("personal");
              }}
            />

            {/* Org list, shown when Company Page is selected */}
            {pickerTarget === "organization" && orgPostingAvailable && (
              <div className="pl-1 space-y-2">
                {orgsLoading && (
                  <div className="flex items-center gap-2 py-2">
                    <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none text-graphite" aria-hidden="true" />
                    <span className="text-xs text-graphite">Loading your pages...</span>
                  </div>
                )}
                {!orgsLoading && orgsError === "token_insufficient_scope" && (
                  <p className="text-xs text-graphite">
                    <a
                      href={startHref("linkedin")}
                      className="max-md:relative max-md:after:absolute max-md:after:content-[''] max-md:after:inset-x-0 max-md:after:-inset-y-[14px] text-ink underline underline-offset-2 hover:no-underline"
                    >
                      Reconnect LinkedIn
                    </a>{" "}
                    to post to a Company Page.
                  </p>
                )}
                {!orgsLoading && orgsError && orgsError !== "token_insufficient_scope" && (
                  <InlineAlert tone="danger">{orgsError}</InlineAlert>
                )}
                {!orgsLoading && !orgsError && orgs !== null && orgs.length === 0 && (
                  <p className="text-xs text-graphite">
                    No pages found. You must be an admin of a LinkedIn Page to post to it.
                  </p>
                )}
                {!orgsLoading && !orgsError && orgs !== null && orgs.length > 0 && (
                  <ChoiceGroup
                    label="LinkedIn Page"
                    layout="cards"
                    options={orgs.map((org) => ({
                      value: org.id,
                      label: org.name,
                      hint: `${org.follower_count.toLocaleString()} followers`,
                      icon: Building2,
                    }))}
                    value={selectedOrgId || null}
                    onChange={(id) => {
                      const org = orgs.find((o) => o.id === id);
                      setSelectedOrgId(id);
                      setSelectedOrgName(org?.name ?? "");
                    }}
                  />
                )}
              </div>
            )}

            {targetError && <InlineAlert tone="danger">{targetError}</InlineAlert>}

            <div className="flex gap-3 pt-1">
              <Button
                variant="primary"
                size="sm"
                onClick={handleSaveTarget}
                disabled={savingTarget || (pickerTarget === "organization" && !selectedOrgId)}
              >
                {savingTarget ? "Saving..." : "Save"}
              </Button>
              <Button variant="secondary" size="sm" onClick={handleCancelPicker}>
                Cancel
              </Button>
            </div>
          </div>
        )}

        {showsAudience && showAudience && (
          <YouTubeAudienceInline
            id={audienceId}
            clientId={clientId}
            connection={connection}
            onSaved={() => {
              closeAudience();
              addToast("Answer saved.", "success");
            }}
            onCancel={closeAudience}
            onSaving={setSavingAudience}
          />
        )}

        {showForm && (
          <div className="mt-4 pt-4 border-t border-border space-y-4">
            {connection.platform === "wordpress" && wpType === null && (
              <fieldset>
                <div className="flex items-center justify-between mb-3">
                  <legend className="text-xs font-medium text-ink">
                    Where is your WordPress site hosted?
                  </legend>
                  <button type="button" onClick={handleCancel}
                    className="max-md:min-h-[44px] max-md:min-w-[44px] text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors">
                    Cancel
                  </button>
                </div>
                <div className="space-y-2">
                  <button
                    type="button"
                    onClick={() => setWpType("self-hosted")}
                    className="w-full text-left px-4 py-3 border border-border hover:border-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 transition-colors duration-150"
                    aria-label="Self-hosted WordPress: your own server or managed host"
                  >
                    <span className="block text-sm font-medium text-ink">Self-hosted WordPress</span>
                    <span className="block text-xs text-graphite mt-0.5">
                      Your own server or managed host: SiteGround, WP Engine, Kinsta, etc.
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setWpType("wordpress-com")}
                    className="w-full text-left px-4 py-3 border border-border hover:border-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 transition-colors duration-150"
                    aria-label="WordPress.com: free or paid site hosted by Automattic"
                  >
                    <span className="block text-sm font-medium text-ink">WordPress.com</span>
                    <span className="block text-xs text-graphite mt-0.5">
                      Free or paid site hosted by Automattic at wordpress.com
                    </span>
                  </button>
                </div>
              </fieldset>
            )}

            {connection.platform === "wordpress" && wpType === "self-hosted" && (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <button type="button" onClick={() => setWpType(null)}
                    className="max-md:min-h-[44px] max-md:min-w-[44px] text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors"
                    aria-label="Back to WordPress hosting type selection">
                    Back
                  </button>
                  <button type="button" onClick={handleCancel}
                    className="max-md:min-h-[44px] max-md:min-w-[44px] text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors">
                    Cancel
                  </button>
                </div>
                <div className="space-y-1">
                  <label htmlFor={`wp-url-${connection.platform}`} className="block text-xs font-medium text-ink">
                    WordPress site URL
                  </label>
                  <input
                    id={`wp-url-${connection.platform}`}
                    type="url"
                    value={wpSiteUrl}
                    onChange={(e) => setWpSiteUrl(e.target.value)}
                    placeholder="https://mysite.com"
                    className="w-full border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm max-md:text-base text-ink placeholder:text-graphite"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor={`wp-user-${connection.platform}`} className="block text-xs font-medium text-ink">
                    WordPress username
                  </label>
                  <input
                    id={`wp-user-${connection.platform}`}
                    type="text"
                    value={wpUsername}
                    onChange={(e) => setWpUsername(e.target.value)}
                    placeholder="admin"
                    className="w-full border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm max-md:text-base text-ink placeholder:text-graphite"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor={`wp-pass-${connection.platform}`} className="block text-xs font-medium text-ink">
                    Application password
                  </label>
                  <input
                    id={`wp-pass-${connection.platform}`}
                    type="password"
                    value={wpPassword}
                    onChange={(e) => setWpPassword(e.target.value)}
                    placeholder="xxxx xxxx xxxx xxxx xxxx xxxx"
                    className="w-full border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm max-md:text-base text-ink placeholder:text-graphite"
                  />
                </div>
                {error && (
                  <p className="text-xs text-danger" role="alert">{error}</p>
                )}
                <div className="flex gap-3 pt-1">
                  <Button
                    variant="primary"
                    onClick={handleConnect}
                    disabled={loading}
                    size="sm"
                  >
                    {loading ? "Connecting" : "Connect"}
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={handleCancel}
                    disabled={loading}
                    size="sm"
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            )}

            {connection.platform === "wordpress" && wpType === "wordpress-com" && (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <button type="button" onClick={() => setWpType(null)}
                    className="max-md:min-h-[44px] max-md:min-w-[44px] text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors"
                    aria-label="Back to WordPress hosting type selection">
                    Back
                  </button>
                  <button type="button" onClick={handleCancel}
                    className="max-md:min-h-[44px] max-md:min-w-[44px] text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors">
                    Cancel
                  </button>
                </div>
                <p className="text-xs text-graphite">
                  You will be redirected to WordPress.com to authorize access.
                </p>
                <a
                  href={startHref("wordpress-com")}
                  onClick={() => setLoading(true)}
                  className="inline-block max-md:inline-flex max-md:items-center max-md:min-h-[44px] max-md:w-full max-md:justify-center px-5 py-2.5 border border-ink text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                  aria-label="Connect with WordPress.com via OAuth"
                >
                  {loading ? "Connecting" : "Connect with WordPress.com"}
                </a>
              </div>
            )}

            {connection.platform === "webflow" && (
              <>
                <div className="space-y-1">
                  <label htmlFor={`wf-token-${connection.platform}`} className="block text-xs font-medium text-ink">
                    Webflow API token
                  </label>
                  <input
                    id={`wf-token-${connection.platform}`}
                    type="text"
                    value={wfToken}
                    onChange={(e) => { setWfToken(e.target.value); setWfCollections(null); setWfCollectionFetchFailed(false); }}
                    className="w-full border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm max-md:text-base text-ink"
                  />
                </div>
                <Button
                  variant="secondary"
                  onClick={handleValidateWebflowToken}
                  disabled={!wfToken || wfValidating}
                  size="sm"
                >
                  {wfValidating ? "Checking" : "Check token"}
                </Button>

                {wfCollections && !wfCollectionFetchFailed && (
                  <div className="space-y-1">
                    <label htmlFor="wf-collection" className="block text-xs font-medium text-ink">
                      CMS collection
                    </label>
                    <select
                      id="wf-collection"
                      value={wfCollectionId}
                      onChange={(e) => setWfCollectionId(e.target.value)}
                      className="w-full border-b border-ink outline-none bg-transparent py-2 text-sm max-md:text-base text-ink"
                    >
                      {wfCollections.map((c) => (
                        <option key={c.id} value={c.id}>{c.name}</option>
                      ))}
                    </select>
                  </div>
                )}

                {wfCollectionFetchFailed && (
                  <div className="space-y-1">
                    <label htmlFor="wf-collection-manual" className="block text-xs font-medium text-ink">
                      Webflow collection ID
                    </label>
                    <input
                      id="wf-collection-manual"
                      type="text"
                      value={wfCollectionId}
                      onChange={(e) => setWfCollectionId(e.target.value)}
                      className="w-full border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm max-md:text-base text-ink"
                    />
                    <p className="text-xs text-graphite">
                      Find the collection ID in Webflow under CMS, then the collection, then Settings.
                    </p>
                  </div>
                )}
              </>
            )}

            {connection.platform === "webflow" && (
              <>
                {error && (
                  <p className="text-xs text-danger" role="alert">{error}</p>
                )}
                <div className="flex gap-3 pt-1">
                  <Button
                    variant="primary"
                    onClick={handleConnect}
                    disabled={loading}
                    size="sm"
                  >
                    {loading ? "Connecting" : "Connect"}
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={handleCancel}
                    disabled={loading}
                    size="sm"
                  >
                    Cancel
                  </Button>
                </div>
              </>
            )}
          </div>
        )}
      </ConnectionCardShell>

      <ConfirmDialog
        isOpen={showDisconnect}
        onClose={closeDisconnect}
        onConfirm={handleDisconnect}
        title={`Disconnect ${label}?`}
        consequences={disconnectConsequences(connection)}
        confirmLabel={`Disconnect ${label}`}
        loadingLabel="Disconnecting"
        tone="danger"
        isLoading={disconnecting}
        error={disconnectError}
        triggerRef={isYouTube ? youtubeFocusRef : disconnectTriggerRef}
      />
    </>
  );
}

export function PlatformConnectionCardSkeleton() {
  return (
    <div className="rounded-none border border-border bg-white p-4 md:p-5" aria-hidden="true" data-skeleton="card">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Skeleton className="size-5" />
          <div className="space-y-1.5">
            <Skeleton className="h-2.5 w-20" />
            <Skeleton className="h-2 w-16" />
          </div>
        </div>
        <Skeleton className="h-8 w-20" />
      </div>
    </div>
  );
}
