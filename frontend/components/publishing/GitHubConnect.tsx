"use client";

import { useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ConnectionCardShell } from "@/components/publishing/ConnectionCardShell";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { publishingApi } from "@/lib/api";
import {
  connectionAccountLine,
  connectionDisplayStatus,
  disconnectConsequences,
  missingPermissionLine,
  reconnectReasonLine,
} from "@/lib/connectionCard";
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
  const [repoLoading, setRepoLoading] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [repoError, setRepoError] = useState<string | null>(null);
  const [disconnectError, setDisconnectError] = useState<string | null>(null);
  const [detectionResult, setDetectionResult] = useState<GitHubDetectionResult | null>(null);
  const [selectedCandidate, setSelectedCandidate] = useState<string | null>(null);
  const [unknownFramework, setUnknownFramework] = useState<string>("jekyll");
  const [manualPublishPath, setManualPublishPath] = useState<string>("");
  const [directCommitDefault, setDirectCommitDefault] = useState<boolean>(connection.direct_commit_default ?? false);
  const disconnectTriggerRef = useRef<HTMLButtonElement>(null);

  const [connectError, setConnectError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);

  const isConnectedNoRepo = connection.connected && !connection.account_identifier;
  const isConnectedWithRepo = connection.connected && !!connection.account_identifier;

  // Merge: fresh mutation result takes priority over stored credential data
  const activeDetection = detectionResult ?? connection.github_detection ?? null;

  const { data: reposData, isLoading: reposLoading } = useQuery({
    queryKey: ["github-repos", clientId],
    queryFn: () => publishingApi.listGitHubRepos(clientId),
    enabled: isConnectedNoRepo,
    staleTime: 60_000,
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
      setDirectCommitDefault(directCommit);
      queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
    },
  });

  async function handleSelectRepo(repoFullName: string) {
    setRepoError(null);
    setRepoLoading(true);
    try {
      await publishingApi.selectGitHubRepo(clientId, repoFullName);
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      detectMutation.mutate();
    } catch (e: unknown) {
      setRepoError(e instanceof Error ? e.message : "Failed to select repository.");
    } finally {
      setRepoLoading(false);
    }
  }

  async function handleDisconnect() {
    setDisconnecting(true);
    setDisconnectError(null);
    try {
      await publishingApi.deleteConnection(clientId, "github_pages");
      await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
      setShowDisconnect(false);
      setDetectionResult(null);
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
    setConnectError(null);
    setConnecting(true);
    try {
      const { installation_id } = await publishingApi.getExistingGithubInstallationId();
      if (installation_id) {
        await publishingApi.connectGithubDirect(clientId, installation_id);
      } else {
        window.location.href = `/api/auth/github?client_id=${clientId}`;
        return;
      }
    } catch (e: unknown) {
      setConnectError(e instanceof Error ? e.message : "GitHub connection failed.");
      return;
    } finally {
      setConnecting(false);
    }
    await queryClient.invalidateQueries({ queryKey: ["platform-connections", clientId] });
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

  const status = connectionDisplayStatus(connection);
  const needsReconnect = status === "reconnect_needed" || status === "missing_permission";

  let primaryAction: ReactNode = null;
  if (!connection.connected || needsReconnect) {
    primaryAction = (
      <Button
        variant={needsReconnect ? "primary" : "secondary"}
        size="sm"
        onClick={handleConnect}
        loading={connecting}
        loadingLabel="Connecting"
        className="max-md:w-full max-md:justify-center"
      >
        {needsReconnect ? "Reconnect GitHub Pages" : "Connect GitHub"}
      </Button>
    );
  }

  const healthLine =
    status === "reconnect_needed"
      ? reconnectReasonLine(connection.reconnect_reason, "GitHub Pages")
      : status === "missing_permission"
        ? `${missingPermissionLine(connection.missing_permissions)} Reconnect GitHub Pages to allow it.`
        : null;

  return (
    <>
      <ConnectionCardShell
        platform="github_pages"
        label="GitHub Pages"
        title={connectionAccountLine(connection)}
        status={status}
        details={healthLine ? <p>{healthLine}</p> : undefined}
        primaryAction={primaryAction}
        onDisconnect={connection.connected ? openDisconnect : undefined}
        disconnectRef={disconnectTriggerRef}
      >
        {connectError && (
          <p className="text-xs text-danger mt-2" role="alert">{connectError}</p>
        )}

        {/* Repo selection — shown when connected but no repo chosen yet */}
        {isConnectedNoRepo && (
          <div className="mt-4 pt-4 border-t border-border space-y-3">
            <p className="text-xs font-medium text-ink">Select a repository to publish to:</p>
            {reposLoading ? (
              <SkeletonGroup label="repositories">
                <Skeleton className="h-8 w-48" />
              </SkeletonGroup>
            ) : reposData?.repos && reposData.repos.length > 0 ? (
              <>
                <select
                  defaultValue=""
                  onChange={(e) => e.target.value && handleSelectRepo(e.target.value)}
                  disabled={repoLoading}
                  className="w-full border-b border-ink outline-none bg-transparent py-2 text-sm text-ink font-mono"
                  aria-label="Select GitHub repository"
                >
                  <option value="" disabled>
                    Choose a repository…
                  </option>
                  {reposData.repos.map((repo) => (
                    <option key={repo.full_name} value={repo.full_name}>
                      {repo.full_name}{repo.private ? " (private)" : ""}
                    </option>
                  ))}
                </select>
                {repoError && (
                  <p className="text-xs text-danger" role="alert">{repoError}</p>
                )}
              </>
            ) : (
              <p className="text-xs text-graphite">
                No repositories found. Make sure the GitHub App has access to at least one repository.
              </p>
            )}
          </div>
        )}

        {/* Detection area — shown when repo is selected */}
        {isConnectedWithRepo && (
          <div className="mt-4 pt-4 border-t border-border">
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
                    className="px-4 py-1.5 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                    aria-label="Check the repository again for its framework"
                  >
                    Check again
                  </button>
                  <button
                    onClick={() => settingsMutation.mutate(!directCommitDefault)}
                    disabled={settingsMutation.isPending}
                    aria-pressed={directCommitDefault}
                    className="px-4 py-1.5 border border-graphite bg-transparent text-graphite text-xs font-medium hover:border-ink hover:text-ink transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-50"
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
                        className={`w-full text-left p-3 rounded-none border transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 ${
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
                    className="px-4 py-2 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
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
                    className="px-4 py-2 border border-ink bg-transparent text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                    aria-label="Check the repository again"
                  >
                    Check again
                  </button>
                </div>
              </div>
            ) : (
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

      <ConfirmDialog
        isOpen={showDisconnect}
        onClose={closeDisconnect}
        onConfirm={handleDisconnect}
        title="Disconnect GitHub Pages?"
        description={
          <>
            To connect a different GitHub account later, first{" "}
            <a
              href="https://github.com/settings/installations"
              target="_blank"
              rel="noopener noreferrer"
              className="text-ink underline underline-offset-2 hover:no-underline"
            >
              remove the PersonnaPress app on GitHub
            </a>
            , then connect again here.
          </>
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
