"use client";

import { useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Check, ExternalLink, RefreshCw } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MAX_PUBLISH_ATTEMPTS } from "@/hooks/usePublishRetry";
import { accountLink, connectedSite, type AccountLink } from "@/lib/accountLink";
import { publishingApi } from "@/lib/api";
import { platformName as nameOf } from "@/lib/publishReadiness";
import { YOUTUBE_STUDIO_URL } from "@/lib/shortPost";
import { cn } from "@/lib/utils";
import { isWebUrl } from "@/components/campaigns/ViewLiveLink";

/** The two answers. The server's own sentences name them, so they never change here alone. */
export const IT_IS_LIVE = "It is live";
export const POST_AGAIN = "Post again anyway";

export interface PostAgainInput {
  /** The Campaign's display status. */
  statusKey: string | undefined;
  /** How many times the publish job has run; undefined without a publish job. */
  attemptCount: number | undefined;
  /** The platform was removed from the Campaign. */
  removed?: boolean;
  /** False when the account is known to be disconnected. */
  connected?: boolean;
  /** The post still waits for a time of its own. Left out where nobody knows which posts wait. */
  waits?: boolean;
}

/** Whether the server takes "Post again anyway" now, and the line under the choices. */
export function postAgainState({ statusKey, attemptCount, removed = false, connected = true, waits = true }: PostAgainInput): {
  offered: boolean;
  note: string | null;
} {
  if (removed) return { offered: false, note: null };
  if (!connected) return { offered: false, note: "To post it again, connect the account first." };
  if (statusKey === "needs_review") return { offered: false, note: "To post it again, approve this Campaign first." };
  if (statusKey === "scheduled" && waits) return { offered: false, note: "To post it again, unschedule this Campaign first." };
  if (attemptCount !== undefined && attemptCount >= MAX_PUBLISH_ATTEMPTS) {
    return { offered: false, note: "No retries are left, so it cannot be posted again from here." };
  }
  const taken = ["failed", "partly_published", "published", "approved", "scheduled"].includes(statusKey ?? "");
  if (!taken || attemptCount === undefined) return { offered: false, note: "It cannot be posted again from here." };
  return { offered: true, note: "Posting again can create a second post." };
}

/** What happened and what to do, for a post without the server's own reason. It names only the choices on offer. */
function unknownResultText(platformName: string, removed: boolean, offered: boolean): string {
  const ifNot = removed
    ? " If it is not, you can leave this as it is."
    : offered
      ? ` If it is not, choose ${POST_AGAIN}.`
      : "";
  return (
    `PersonPress does not know if this post went out to ${platformName}, so it may already be live. ` +
    `Check your ${platformName} account. If the post is there, choose ${IT_IS_LIVE}.${ifNot}`
  );
}

interface ChoicesProps {
  platform: string;
  platformName: string;
  account: AccountLink | null;
  again: ReturnType<typeof postAgainState>;
  confirming: boolean;
  retrying: boolean;
  onConfirm: () => void;
  onPostAgain: () => void;
  /** In the publish bar, which stays on screen: as low as it can be. */
  compact?: boolean;
  /** Where posting again goes, when that is not where the post was sent. */
  sendsTo?: string;
  againRef?: RefObject<(HTMLButtonElement & HTMLAnchorElement) | null>;
}

const LOOK_LINK = "inline-block text-sm text-ink underline underline-offset-4 hover:no-underline max-md:py-3";

/** A channel's page hides some of its Shorts, and a Short that is missed there would be posted twice. */
function StudioNote({ compact }: { compact: boolean }) {
  const text = "A private or unlisted Short, or one that YouTube is still processing, shows only in YouTube Studio.";
  const link = (
    <a href={YOUTUBE_STUDIO_URL} target="_blank" rel="noopener noreferrer" className={LOOK_LINK}>
      Open YouTube Studio
      <ExternalLink className="ml-1.5 inline size-3.5 align-[-2px]" aria-hidden="true" />
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  );
  if (compact) return <p className="mt-1">{text} {link}</p>;
  return (
    <>
      <p className="md:mt-2">{text}</p>
      {link}
    </>
  );
}

/** Look first, then answer: the account's page, "It is live", and "Post again anyway" after it. */
function UnknownResultChoices({
  platform,
  platformName,
  account,
  again,
  confirming,
  retrying,
  onConfirm,
  onPostAgain,
  compact = false,
  sendsTo,
  againRef,
}: ChoicesProps) {
  return (
    <>
      {compact && account ? " " : null}
      {account ? (
        <a
          href={account.href}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(LOOK_LINK, !compact && "md:mt-2")}
        >
          {account.label}
          <ExternalLink className="ml-1.5 inline size-3.5 align-[-2px]" aria-hidden="true" />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      ) : null}
      {platform === "youtube" ? <StudioNote compact={compact} /> : null}
      <div className={cn("flex flex-wrap items-center gap-x-3", compact ? "mt-1 gap-y-1" : "mt-3 gap-y-2")}>
        <Button
          variant="secondary"
          size="sm"
          iconStart={Check}
          loading={confirming}
          loadingLabel="Saving"
          disabled={retrying}
          aria-label={confirming ? undefined : `${IT_IS_LIVE}. I checked ${platformName} and the post is there.`}
          onClick={onConfirm}
        >
          {IT_IS_LIVE}
        </Button>
        {again.offered ? (
          <Button
            ref={againRef}
            variant="quiet"
            size="sm"
            iconStart={RefreshCw}
            loading={retrying}
            loadingLabel={`Posting to ${sendsTo ?? platformName}`}
            disabled={confirming}
            aria-label={retrying ? undefined : `${POST_AGAIN}. I checked ${platformName} and the post is not there.`}
            onClick={onPostAgain}
          >
            {POST_AGAIN}
          </Button>
        ) : null}
        {again.note ? (
          <p className={cn("text-[0.8125rem] text-ink", !compact && "basis-full")}>{again.note}</p>
        ) : null}
      </div>
    </>
  );
}

export interface UnknownResultAlertProps extends Omit<ChoicesProps, "compact" | "sendsTo" | "againRef"> {
  /** The server's reason (`publish_error`). */
  message?: string | null;
  /** The platform was removed from the Campaign: only "It is live" is left. */
  removed?: boolean;
}

/**
 * At the top of a destination card: PersonPress sent the post and never got
 * the platform's answer. Not an error but a question, so it uses the kit's
 * "needs your action" tone.
 */
export function UnknownResultAlert({ message, removed = false, ...choices }: UnknownResultAlertProps) {
  // Only a reason that leads to the choices is shown: another one would contradict them.
  const { offered } = choices.again;
  const reason =
    !removed && message?.includes(IT_IS_LIVE) && (offered || !message.includes(POST_AGAIN)) ? message : null;
  return (
    <InlineAlert tone="act" title={`Is this post live on ${choices.platformName}?`}>
      <p>{reason ?? unknownResultText(choices.platformName, removed, offered)}</p>
      <UnknownResultChoices {...choices} />
    </InlineAlert>
  );
}

export interface UnknownResultLineProps
  extends Omit<ChoicesProps, "account" | "again" | "compact" | "sendsTo" | "againRef" | "retrying" | "onPostAgain"> {
  clientId: string;
  statusKey: string | undefined;
  attemptCount: number | undefined;
  removed?: boolean;
  waits?: boolean;
  /** Platforms that are being posted to again, by the name they are sent under. */
  retrying: Readonly<Record<string, boolean>>;
  /** `to`: the name of the connected account, WordPress.com or a WordPress site of its own. */
  onPostAgain: (to: string) => void;
}

/**
 * The same choices in the publish bar, for a destination with no card
 * (WordPress, Webflow, GitHub). The line under the page title asks the question.
 * When the client switched to the other WordPress since, posting again goes to
 * that site: it is named here, and once more before anything is sent.
 */
export function UnknownResultLine({
  platform,
  clientId,
  statusKey,
  attemptCount,
  removed = false,
  waits,
  retrying,
  onPostAgain,
  ...choices
}: UnknownResultLineProps) {
  const { data, refetch } = useQuery({
    queryKey: ["platform-connections", clientId],
    queryFn: () => publishingApi.listConnections(clientId),
    staleTime: 30_000,
  });
  const site = connectedSite(platform, data?.items);
  const [asking, setAsking] = useState(false);
  const againRef = useRef<HTMLButtonElement & HTMLAnchorElement>(null);
  const again = postAgainState({ statusKey, attemptCount, removed, connected: !data || !!site, waits });
  const other = site && site.name !== platform ? site : null;
  const to = other ? nameOf(other.name) : choices.platformName;
  const address = other?.connection.account_identifier?.trim();
  const host = isWebUrl(address) ? new URL(address).host : null;

  async function postAgain() {
    // Pressed before the accounts were there: look first where it goes.
    const found = data ? site : connectedSite(platform, (await refetch()).data?.items);
    if (found && found.name !== platform) setAsking(true);
    else onPostAgain(platform);
  }

  return (
    <>
      <UnknownResultChoices
        {...choices}
        platform={platform}
        compact
        account={accountLink(platform, data?.items)}
        again={
          other && again.offered
            ? { offered: true, note: `Posting again goes to your ${to} site${host ? `, ${host}` : ""}.` }
            : again
        }
        sendsTo={to}
        againRef={againRef}
        retrying={!!retrying[site?.name ?? platform]}
        onPostAgain={() => void postAgain()}
      />
      {/* Outside the bar, which would hold it under the page's own header. */}
      {asking && other
        ? createPortal(
            <ConfirmDialog
              isOpen
              onClose={() => setAsking(false)}
              onConfirm={() => {
                setAsking(false);
                onPostAgain(other.name);
              }}
              title={`Post to your ${to} site?`}
              description={`${choices.platformName} is not connected any more, so the article goes to ${host ?? `your ${to} site`}. If it is also live on ${choices.platformName}, it stays there too.`}
              confirmLabel={`Post to ${to}`}
              triggerRef={againRef}
            />,
            document.body,
          )
        : null}
    </>
  );
}
