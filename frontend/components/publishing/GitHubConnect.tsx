"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { ConnectionCardShell } from "@/components/publishing/ConnectionCardShell";
import { GitHubAccountPicker } from "@/components/publishing/GitHubAccountPicker";
import { GitHubRepositoryPicker } from "@/components/publishing/GitHubRepositoryPicker";
import { Skeleton } from "@/components/ui/Skeleton";
import { useLeaveForGitHub } from "@/hooks/useLeaveForGitHub";
import { publishingApi } from "@/lib/api";
import {
  connectionAccountLine,
  connectionDisplayStatus,
  disconnectConsequences,
  missingPermissionLine,
  reconnectReasonLine,
} from "@/lib/connectionCard";
import {
  GITHUB_FAILED,
  GITHUB_FINISH_PARAM,
  GITHUB_REQUESTED_VALUE,
  GITHUB_UPDATED_VALUE,
  finishGitHubSignIn,
  githubNotice,
  githubStartHref,
  githubWayOn,
  isGitHubFlow,
  isGitHubInstallationGone,
  isOwnerAsked,
  rememberOwnerAsked,
  type GitHubAccountChoice,
  type GitHubNotice,
} from "@/lib/githubSignIn";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { GitHubDetectionResult, PlatformConnectionStatus } from "@/lib/types";

const FRAMEWORK_NAMES: Record<string, string> = {
  jekyll: "Jekyll",
  astro: "Astro",
  hugo: "Hugo",
  eleventy: "Eleventy",
  docusaurus: "Docusaurus",
  mkdocs: "MkDocs",
  nextjs: "Next.js",
  plain_static: "Plain Static",
};

const SELECTABLE_FRAMEWORKS = [
  "jekyll",
  "astro",
  "hugo",
  "eleventy",
  "docusaurus",
  "mkdocs",
  "nextjs",
  "plain_static",
];

function getPublishPathDisplay(framework: string, publishPath: string): string {
  if (!publishPath || publishPath === "/") return "slug.md";
  const base = publishPath.endsWith("/") ? publishPath : `${publishPath}/`;
  const filename = framework === "jekyll" ? "YYYY-MM-DD-slug.md" : "slug.md";
  return `${base}${filename}`;
}

interface Props {
  clientId: string;
  connection: PlatformConnectionStatus;
}

export function GitHubConnect({ clientId, connection }: Props) {
  const queryClient = useQueryClient();
  const [showDisconnect, setShowDisconnect] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [disconnectError, setDisconnectError] = useState<string | null>(null);
  const [detectionResult, setDetectionResult] = useState<GitHubDetectionResult | null>(null);
  const [selectedCandidate, setSelectedCandidate] = useState<string | null>(null);
  const [unknownFramework, setUnknownFramework] = useState<string>("jekyll");
  const [manualPublishPath, setManualPublishPath] = useState<string>("");
  // Set by a click here, until the connection is another one.
  const [savedDirectCommit, setSavedDirectCommit] = useState<boolean | null>(null);
  const directCommitDefault = savedDirectCommit ?? connection.direct_commit_default ?? false;
  const disconnectTriggerRef = useRef<HTMLButtonElement>(null);

  // How the last try ended, when a toast is not enough.
  const [notice, setNotice] = useState<GitHubNotice | null>(null);
  const [ownerAsked, setOwnerAsked] = useState(() => isOwnerAsked(clientId));
  const [connecting, setConnecting] = useState(false);
  const { leaving, leave } = useLeaveForGitHub();
  const [accountChoice, setAccountChoice] = useState<GitHubAccountChoice | null>(null);
  // GitHub saved a change on its side without saying which account it was for.
  const [updatedOnGitHub, setUpdatedOnGitHub] = useState(false);
  const [changing, setChanging] = useState(false);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const addToast = useUIStore((s) => s.addToast);

  // Back from GitHub: bring this card into view, it is the last one on the page,
  // and say how it went. The marker leaves the address first, because a sign-in
  // can be finished only once.
  useEffect(() => {
    const url = new URL(window.location.href);
    const marker = url.searchParams.get(GITHUB_FINISH_PARAM);
    if (marker === null) return;
    url.searchParams.delete(GITHUB_FINISH_PARAM);
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
    focusCard();
    void showReturn(marker);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Connected in the end, here or in another tab: there is nothing to wait for.
  useEffect(() => {
    if (connection.connected) rememberOwnerAsked(clientId, false);
  }, [clientId, connection.connected]);

  const isConnectedNoRepo = connection.connected && !connection.account_identifier;
  const isConnectedWithRepo = connection.connected && !!connection.account_identifier;

  // Merge: fresh mutation result takes priority over stored credential data
  const activeDetection = detectionResult ?? connection.github_detection ?? null;

  const repositories = useQuery({
    queryKey: ["github-repos", clientId],
    queryFn: () => publishingApi.listGitHubRepos(clientId),
    enabled: isConnectedNoRepo || changing,
    staleTime: 60_000,
    // Asking again does not help while the person has something to do at GitHub.
    retry: (count, error) => !githubWayOn(clientId, error) && count < 1,
  });

  const detectMutation = useMutation({
    mutationFn: () => publishingApi.detectFramework(clientId),
    onSuccess: (data) => {
      setDetectionResult(data);
      setSelectedCandidate(data.candidates[0]?.framework ?? null);
      queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
    },
  });

  const frameworkMutation = useMutation({
    mutationFn: ({ framework, publishPath }: { framework: string; publishPath?: string }) =>
      publishingApi.setFramework(clientId, framework, publishPath),
    onSuccess: (data) => {
      setDetectionResult(data);
      setManualPublishPath("");
      queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
    },
  });

  const settingsMutation = useMutation({
    mutationFn: (directCommit: boolean) => publishingApi.updateGitHubSettings(clientId, directCommit),
    onSuccess: (_, directCommit) => {
      setSavedDirectCommit(directCommit);
      queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
    },
  });

  function focusCard() {
    titleRef.current?.closest("article")?.scrollIntoView?.({ block: "center" });
    titleRef.current?.focus({ preventScroll: true });
  }

  /** What was found out or set for the repository before does not count any more. */
  function forgetRepository() {
    setDetectionResult(null);
    setSelectedCandidate(null);
    setManualPublishPath("");
    setSavedDirectCommit(null);
    setChanging(false);
    detectMutation.reset();
  }

  async function handleRepositorySaved(repository: string) {
    await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
    forgetRepository();
    addToast(`Posts go to ${repository}.`, "success");
    // The button that was clicked is gone.
    titleRef.current?.focus({ preventScroll: true });
    detectMutation.mutate();
  }

  async function handleDisconnect() {
    setDisconnecting(true);
    setDisconnectError(null);
    try {
      await publishingApi.deleteConnection(clientId, "github_pages");
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      setShowDisconnect(false);
      setNotice(null);
      setUpdatedOnGitHub(false);
      setOwnerAsked(false);
      forgetRepository();
    } catch (e: unknown) {
      setDisconnectError(e instanceof Error && e.message ? e.message : "Could not disconnect. Try again.");
    } finally {
      setDisconnecting(false);
    }
  }

  function openDisconnect() {
    setDisconnectError(null);
    setShowDisconnect(true);
  }

  function closeDisconnect() {
    setShowDisconnect(false);
    setDisconnectError(null);
  }

  function handleRescan() {
    setDetectionResult(null);
    detectMutation.mutate();
  }

  function handleConfirmCandidate() {
    const fw = selectedCandidate ?? activeDetection?.candidates[0]?.framework;
    if (fw) frameworkMutation.mutate({ framework: fw });
  }

  function handleConfirmUnknown() {
    frameworkMutation.mutate({ framework: unknownFramework });
  }

  async function handleConnect() {
    setNotice(null);
    setUpdatedOnGitHub(false);
    setConnecting(true);
    try {
      const { installation_id } = await publishingApi.getExistingGithubInstallationId(clientId);
      if (!installation_id) {
        leave(githubStartHref(clientId));
        return;
      }
      const { account_identifier } = await publishingApi.connectGithubDirect(clientId, installation_id);
      await handleAccountConnected(account_identifier);
    } catch (e: unknown) {
      const wayOn = githubWayOn(clientId, e);
      if (wayOn) leave(wayOn);
      else setNotice({ tone: "danger", text: e instanceof Error && e.message ? e.message : GITHUB_FAILED });
    } finally {
      setConnecting(false);
    }
  }

  async function refreshConnection() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] }),
      queryClient.invalidateQueries({ queryKey: ["github-repos", clientId] }),
    ]);
  }

  async function showReturn(marker: string) {
    if (isGitHubFlow(marker)) return finishSignIn(marker);
    if (marker === GITHUB_UPDATED_VALUE) {
      await refreshConnection();
      setUpdatedOnGitHub(true);
    } else if (marker === GITHUB_REQUESTED_VALUE) {
      if (connection.connected) {
        // It is another account that waits. This one keeps working.
        setNotice({
          tone: "info",
          text: "GitHub asked an owner of the organization to approve PersonPress. Once they have, come back and choose that account here.",
        });
      } else {
        rememberOwnerAsked(clientId, true);
        setOwnerAsked(true);
      }
    } else {
      setNotice(githubNotice(marker));
    }
  }

  async function finishSignIn(flow: string) {
    setNotice(null);
    setConnecting(true);
    try {
      const outcome = await finishGitHubSignIn(clientId, flow);
      if (outcome.status === "connected") {
        await handleAccountConnected(outcome.account_identifier);
      } else if (outcome.status === "choose") {
        setAccountChoice(outcome);
      } else if (outcome.status === "install") {
        leave(githubStartHref(clientId, { install: true }));
      } else {
        setNotice({
          tone: "info",
          text: "GitHub has not confirmed the installation yet. That can take a minute. If an owner has to approve it, wait for that, then try again.",
        });
      }
    } catch (e: unknown) {
      setNotice({ tone: "danger", text: e instanceof Error && e.message ? e.message : GITHUB_FAILED });
    } finally {
      setConnecting(false);
    }
  }

  async function handleAccountConnected(repository: string | null) {
    setAccountChoice(null);
    setOwnerAsked(false);
    forgetRepository();
    await refreshConnection();
    addToast(
      repository ? `GitHub connected. Posts go to ${repository}.` : "GitHub connected. Choose a repository to publish to.",
      "success",
    );
  }

  function handleConfirmPublishPath() {
    const fw = activeDetection?.detected_framework ?? "nextjs";
    if (manualPublishPath.trim()) {
      frameworkMutation.mutate({ framework: fw, publishPath: manualPublishPath.trim() });
    }
  }

  const isAmbiguous = !!activeDetection?.candidates?.length;
  const isUnknown = !isAmbiguous && activeDetection?.detected_framework === "unknown";
  const isConfident = !!activeDetection && !isAmbiguous && !isUnknown;

  const storedStatus = connectionDisplayStatus(connection);
  const needsReconnect = storedStatus === "reconnect_needed" || storedStatus === "missing_permission";
  const choosing = (isConnectedNoRepo || changing) && !needsReconnect;
  const listError = choosing ? repositories.error : null;
  // The app was removed from the account or suspended there. We only find out when we ask GitHub.
  const isGone = connection.connected && !needsReconnect
    && (isGitHubInstallationGone(listError) || isGitHubInstallationGone(detectMutation.error));
  const status = isGone ? "reconnect_needed" : storedStatus;
  // Connections from before do not know the account's name, but every repository starts with it.
  const account = connection.github_account ?? repositories.data?.repos[0]?.full_name.split("/")[0];
  const busy = connecting || leaving;

  let primaryAction: ReactNode = null;
  if (!connection.connected || needsReconnect) {
    primaryAction = (
      <Button
        variant={needsReconnect ? "primary" : "secondary"}
        size="sm"
        onClick={handleConnect}
        loading={busy}
        loadingLabel={leaving ? "Opening GitHub" : "Connecting"}
        className="max-md:w-full max-md:justify-center"
      >
        {needsReconnect ? "Reconnect GitHub Pages" : "Connect GitHub"}
      </Button>
    );
  }

  let details: ReactNode = null;
  if (!connection.connected) {
    details = <p>You sign in to GitHub, then choose the account and repository your site is published from.</p>;
  } else if (storedStatus === "reconnect_needed") {
    details = (
      <p>
        {connection.reconnect_reason === "signed_out"
          ? "GitHub no longer accepts this connection."
          : reconnectReasonLine(connection.reconnect_reason, "GitHub Pages")}
      </p>
    );
  } else if (storedStatus === "missing_permission") {
    details = <p>{missingPermissionLine(connection.missing_permissions)} Reconnect GitHub Pages to allow it.</p>;
  } else if (isGone) {
    details = null; // the alert in the card says it
  } else if (isConnectedNoRepo) {
    details = <p>Not finished: choose a repository before anything can be published.</p>;
  } else {
    details = (
      <p>
        Posts to this repository.{" "}
        <button
          type="button"
          onClick={() => setChanging((open) => !open)}
          aria-expanded={changing}
          className="text-ink underline underline-offset-2 hover:no-underline max-md:relative max-md:after:absolute max-md:after:inset-x-0 max-md:after:-inset-y-[14px] max-md:after:content-['']"
        >
          Change where it posts
        </button>
      </p>
    );
  }

  return (
    <>
      <ConnectionCardShell
        platform="github_pages"
        label="GitHub Pages"
        title={connectionAccountLine({ ...connection, github_account: account })}
        status={status}
        details={details}
        primaryAction={primaryAction}
        onDisconnect={connection.connected ? openDisconnect : undefined}
        disconnectRef={disconnectTriggerRef}
        titleRef={titleRef}
      >
        {notice ? (
          <InlineAlert tone={notice.tone} live className="mt-4">
            {notice.text}
          </InlineAlert>
        ) : (
          ownerAsked &&
          !connection.connected && (
            <InlineAlert tone="info" live className="mt-4">
              GitHub asked an owner of the organization to approve PersonPress. Once they have, come back and click
              Connect GitHub.
            </InlineAlert>
          )
        )}
        {connecting && !primaryAction && (
          <p className="mt-2 text-xs text-graphite" role="status">Checking your GitHub accounts</p>
        )}
        {updatedOnGitHub && (
          <InlineAlert tone="info" live className="mt-4">
            {!connection.connected
              ? "That GitHub account already has PersonPress. To connect it here, "
              : `${listError ? "" : "Your changes on GitHub are loaded. "}To switch to a GitHub account that already has PersonPress, `}
            remove PersonPress from that account on GitHub, then install it again. That cuts off every other connection
            that uses it. If you do not want that, write to support@personnapress.com.
          </InlineAlert>
        )}

        {isGone ? (
          <InlineAlert
            tone="act"
            live
            className="mt-4"
            action={{
              children: "Choose a GitHub account",
              onClick: () => leave(githubStartHref(clientId, { choose: true })),
              loading: leaving,
              loadingLabel: "Opening GitHub",
            }}
          >
            PersonPress cannot open this GitHub account any more. The app was removed or suspended there.
          </InlineAlert>
        ) : (
          choosing && (
            <GitHubRepositoryPicker
              clientId={clientId}
              list={repositories}
              current={connection.account_identifier ?? null}
              leaving={leaving}
              leave={leave}
              onSaved={handleRepositorySaved}
              onCancel={isConnectedWithRepo ? () => setChanging(false) : undefined}
            />
          )
        )}

        {/* Detection area — shown when repo is selected */}
        {isConnectedWithRepo && !needsReconnect && !isGone && !changing && (
          <div className="mt-4 pt-4 border-t border-border">
            {detectMutation.isError && (
              <InlineAlert
                tone="danger"
                className={activeDetection ? "mb-4" : undefined}
                action={{ children: "Try again", onClick: handleRescan }}
              >
                Could not check the repository for its framework.
              </InlineAlert>
            )}
            {detectMutation.isPending ? (
              /* Scanning state */
              <div aria-live="polite">
                <p className="text-[13px] font-mono text-graphite mb-3">Scanning repository…</p>
                <div className="space-y-2">
                  <Skeleton className="h-4 w-48" />
                  <Skeleton className="h-3 w-64" />
                  <Skeleton className="h-3 w-40" />
                </div>
              </div>
            ) : isConfident ? (
              /* Confident result */
              <div
                className="bg-white border border-border rounded-none p-4 hover:shadow-[4px_4px_0px_#111111] transition-shadow"
                aria-live="polite"
              >
                <p className="text-[15px] font-medium text-ink">
                  {FRAMEWORK_NAMES[activeDetection!.detected_framework] ?? activeDetection!.detected_framework}
                </p>
                {activeDetection!.signals.length > 0 && (
                  <p className="text-[12px] font-mono text-graphite mt-1">
                    {activeDetection!.signals.join(" · ")}
                  </p>
                )}
                <p className="text-[12px] font-mono font-bold text-ink mt-1">
                  {getPublishPathDisplay(activeDetection!.detected_framework, activeDetection!.publish_path)}
                </p>
                {activeDetection!.confidence === "low" && activeDetection!.detected_framework === "nextjs" && (
                  <div className="mt-3 pt-3 border-t border-border space-y-2">
                    <p className="text-[14px] text-graphite" style={{ fontFamily: "Inter, sans-serif" }}>
                      Content folder not detected. Confirm your publish path before your first post.
                    </p>
                    <input
                      type="text"
                      value={manualPublishPath}
                      onChange={(e) => setManualPublishPath(e.target.value)}
                      placeholder="e.g. content/blog"
                      className="w-full border-b border-ink outline-none bg-transparent py-2 text-sm text-ink font-mono"
                      aria-label="Custom publish path"
                    />
                    <Button
                      variant="primary"
                      onClick={handleConfirmPublishPath}
                      disabled={frameworkMutation.isPending || !manualPublishPath.trim()}
                    >
                      {frameworkMutation.isPending ? "Saving…" : "Confirm path"}
                    </Button>
                  </div>
                )}
                <div className="mt-3 flex flex-wrap items-center gap-3">
                  <button
                    onClick={handleRescan}
                    disabled={detectMutation.isPending}
                    className="px-4 py-1.5 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors"
                    aria-label="Check the repository again for its framework"
                  >
                    Check again
                  </button>
                  <button
                    onClick={() => settingsMutation.mutate(!directCommitDefault)}
                    disabled={settingsMutation.isPending}
                    aria-pressed={directCommitDefault}
                    className="px-4 py-1.5 border border-graphite bg-transparent text-graphite text-xs font-medium hover:border-ink hover:text-ink transition-colors disabled:opacity-50"
                  >
                    {directCommitDefault ? "Default to direct commit: on" : "Default to direct commit"}
                  </button>
                </div>
              </div>
            ) : isAmbiguous ? (
              /* Ambiguous result — radio-style cards */
              <div aria-live="polite">
                <p className="text-xs font-medium text-ink mb-3">Multiple frameworks detected. Choose one:</p>
                <div className="space-y-2">
                  {activeDetection!.candidates.map((candidate) => {
                    const isSelected = (selectedCandidate ?? activeDetection!.candidates[0].framework) === candidate.framework;
                    return (
                      <button
                        key={candidate.framework}
                        onClick={() => setSelectedCandidate(candidate.framework)}
                        className={`w-full text-left p-3 rounded-none border transition-all ${
                          isSelected
                            ? "bg-highlighter border-ink shadow-[4px_4px_0px_#111111]"
                            : "bg-white border-border"
                        }`}
                        aria-pressed={isSelected}
                        aria-label={`Select ${FRAMEWORK_NAMES[candidate.framework] ?? candidate.framework}`}
                      >
                        <p className="text-sm font-medium text-ink">
                          {FRAMEWORK_NAMES[candidate.framework] ?? candidate.framework}
                        </p>
                        <p className="text-[12px] font-mono text-graphite mt-0.5">
                          {getPublishPathDisplay(candidate.framework, candidate.publish_path)}
                        </p>
                      </button>
                    );
                  })}
                </div>
                <div className="mt-3 flex gap-2">
                  <Button
                    variant="primary"
                    onClick={handleConfirmCandidate}
                    disabled={frameworkMutation.isPending}
                  >
                    {frameworkMutation.isPending ? "Saving…" : "Confirm selection"}
                  </Button>
                  <button
                    onClick={handleRescan}
                    disabled={detectMutation.isPending}
                    className="px-4 py-2 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors"
                    aria-label="Check the repository again"
                  >
                    Check again
                  </button>
                </div>
              </div>
            ) : isUnknown ? (
              /* Unknown result — manual dropdown */
              <div aria-live="polite">
                <p className="text-sm text-graphite mb-3">
                  Framework not detected. Choose your publish format manually.
                </p>
                <select
                  value={unknownFramework}
                  onChange={(e) => setUnknownFramework(e.target.value)}
                  className="w-full border-b border-ink outline-none bg-transparent py-2 text-sm text-ink mb-3"
                  aria-label="Select blog framework"
                >
                  {SELECTABLE_FRAMEWORKS.map((fw) => (
                    <option key={fw} value={fw}>
                      {FRAMEWORK_NAMES[fw] ?? fw}
                    </option>
                  ))}
                </select>
                <div className="flex gap-2">
                  <Button
                    variant="primary"
                    onClick={handleConfirmUnknown}
                    disabled={frameworkMutation.isPending}
                  >
                    {frameworkMutation.isPending ? "Saving…" : "Save selection"}
                  </Button>
                  <button
                    onClick={handleRescan}
                    disabled={detectMutation.isPending}
                    className="px-4 py-2 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors"
                    aria-label="Check the repository again"
                  >
                    Check again
                  </button>
                </div>
              </div>
            ) : detectMutation.isError ? null : (
              /* No detection yet (page refresh) — prompt to scan */
              <button
                onClick={handleRescan}
                className="text-xs text-graphite hover:text-ink underline underline-offset-2 transition-colors"
                aria-label="Scan repository for framework"
              >
                Scan repository for framework
              </button>
            )}
          </div>
        )}
      </ConnectionCardShell>

      {accountChoice && (
        <GitHubAccountPicker
          clientId={clientId}
          choice={accountChoice}
          onConnected={handleAccountConnected}
          onClose={() => setAccountChoice(null)}
          returnFocusRef={titleRef}
        />
      )}

      <ConfirmDialog
        isOpen={showDisconnect}
        onClose={closeDisconnect}
        onConfirm={handleDisconnect}
        title="Disconnect GitHub Pages?"
        description={
          isConnectedWithRepo && !needsReconnect && !isGone
            ? "To use another repository or GitHub account, choose \"Change where it posts\" instead."
            : undefined
        }
        consequences={disconnectConsequences(connection)}
        confirmLabel="Disconnect GitHub Pages"
        loadingLabel="Disconnecting"
        tone="danger"
        isLoading={disconnecting}
        error={disconnectError}
        triggerRef={disconnectTriggerRef}
      />
    </>
  );
}
