"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { Building2, UserRound } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { Dialog } from "@/components/ui/Dialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useLeaveForGitHub } from "@/hooks/useLeaveForGitHub";
import { publishingApi } from "@/lib/api";
import {
  GITHUB_FAILED,
  githubStartHref,
  isGitHubInstallationGone,
  needsGitHubSignIn,
  type GitHubAccountChoice,
  type GitHubAccountOption,
} from "@/lib/githubSignIn";

interface Props {
  clientId: string;
  choice: GitHubAccountChoice;
  /** Gets the repository that stayed chosen, or null when one has to be picked. */
  onConnected: (repository: string | null) => void | Promise<void>;
  onClose: () => void;
  /** Gets the focus when the dialog closes: the person came from GitHub, not from a button. */
  returnFocusRef: RefObject<HTMLElement | null>;
}

/** Why an account cannot be chosen, and who can change that. `gone` is found out when connecting. */
const BLOCKED: Record<Exclude<GitHubAccountOption["state"], "ok"> | "gone", string> = {
  read_only:
    "You cannot write to any repository PersonPress can open here. Ask an owner for write access, or to add your repository to PersonPress.",
  suspended: "PersonPress is suspended here. Whoever owns the account can turn it back on in GitHub.",
  closed:
    "GitHub did not let us read this account. If it uses single sign-on, sign in to it on GitHub, then check again. If not, ask an owner.",
  failed: "GitHub did not answer for this account. Try again in a minute.",
  gone: "PersonPress was removed or suspended here. An owner can put it back on GitHub.",
};

/** Reading the accounts again can help these by itself. */
const CAN_PASS: ReadonlySet<string> = new Set(["closed", "failed", "gone"]);

const LINK =
  "text-left text-xs text-graphite underline underline-offset-2 transition-colors hover:text-ink disabled:opacity-40 max-md:min-h-[44px]";

function describe({ type, repositories }: Pick<GitHubAccountOption, "type" | "repositories">): string {
  const kind = type === "Organization" ? "Organization" : "Personal account";
  return `${kind}, ${repositories} ${repositories === 1 ? "repository" : "repositories"} you can write to`;
}

/** Which GitHub account to publish to, when the person has to decide. */
export function GitHubAccountPicker({ clientId, choice, onConnected, onClose, returnFocusRef }: Props) {
  const { proof, current_repository: repository } = choice;
  const missing = choice.missing || null;
  const [gone, setGone] = useState<string[]>([]);
  const accounts = choice.accounts.map((a) => ({ ...a, state: gone.includes(a.installation_id) ? "gone" as const : a.state }));
  const usable = accounts.filter((a) => a.state === "ok");
  const [selected, setSelected] = useState<string | null>(
    // The only one is chosen too, unless the person just installed another one.
    () => choice.preselected ?? (usable.length === 1 && !missing ? usable[0].installation_id : null),
  );
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { leaving, leave } = useLeaveForGitHub();
  const busy = connecting || leaving;
  const introRef = useRef<HTMLParagraphElement>(null);

  const addAccount = () => leave(githubStartHref(clientId, { install: true }));
  const checkAgain = () => leave(githubStartHref(clientId, { choose: true, installationId: missing ?? undefined }));

  const chosen = usable.find((a) => a.installation_id === selected);
  const dropsRepository = repository !== null && chosen !== undefined && !chosen.keeps_repository;

  // Under a long list both alerts can start out of sight, with the main button still in reach.
  const alertsRef = useRef<HTMLDivElement>(null);
  const showsAlert = dropsRepository || error !== null;
  useEffect(() => {
    if (showsAlert) alertsRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [showsAlert, selected]);

  // One place for each way on: the main button, the notice or a link.
  const checkIsMain = usable.length === 0 && (missing !== null || accounts.some((a) => CAN_PASS.has(a.state)));
  const checkIsInNotice = missing !== null && !checkIsMain;
  const showCheckLink = !checkIsMain && !checkIsInNotice && usable.length < accounts.length;
  const showAddLink = usable.length > 0 || checkIsMain;

  async function connect() {
    if (!chosen) return;
    setConnecting(true);
    setError(null);
    try {
      const { account_identifier } = await publishingApi.connectGithubDirect(clientId, chosen.installation_id, proof);
      await onConnected(account_identifier);
    } catch (e: unknown) {
      setConnecting(false);
      if (needsGitHubSignIn(e)) {
        // The list is only good for ten minutes: get a new one.
        checkAgain();
      } else if (isGitHubInstallationGone(e)) {
        setGone((before) => [...before, chosen.installation_id]);
        setSelected(null);
        setError(`PersonPress cannot open ${chosen.login} any more.${usable.length > 1 ? " Choose another account." : ""}`);
      } else {
        setError(e instanceof Error && e.message ? e.message : GITHUB_FAILED);
      }
    }
  }

  return (
    <Dialog
      isOpen
      onClose={onClose}
      dismissible={!busy}
      title="Choose a GitHub account"
      titleId="github-account-picker-title"
      descriptionId={`github-account-picker-desc${missing ? " github-account-picker-missing" : ""}`}
      initialFocusRef={introRef}
      triggerRef={returnFocusRef}
      className="md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto"
    >
      <p
        ref={introRef}
        id="github-account-picker-desc"
        tabIndex={-1}
        className="mb-4 text-sm text-graphite [overflow-wrap:anywhere] focus-visible:outline-none!"
      >
        {usable.length === 0
          ? "None of these accounts can be connected yet. The reason is under each one."
          : repository
            ? `Posts go to ${repository} now.`
            : "You pick the repository next."}
      </p>

      {missing && (
        <InlineAlert
          tone="info"
          className="mb-4"
          action={
            checkIsInNotice
              ? {
                  children: "Check my accounts again",
                  onClick: checkAgain,
                  disabled: connecting,
                  loading: leaving,
                  loadingLabel: "Opening GitHub",
                }
              : undefined
          }
        >
          <span id="github-account-picker-missing">
            GitHub does not list the account you just added yet. That can take a minute.
          </span>
        </InlineAlert>
      )}

      <ChoiceGroup
        label="GitHub account"
        layout="cards"
        options={accounts.map((account) => ({
          value: account.installation_id,
          label: account.login,
          icon: account.type === "Organization" ? Building2 : UserRound,
          badge: account.in_use ? "In use now" : undefined,
          hint: account.state === "ok" ? describe(account) : undefined,
          disabledReason: account.state === "ok" ? undefined : BLOCKED[account.state],
        }))}
        value={selected}
        onChange={(value) => {
          setSelected(value);
          setError(null);
        }}
      />

      <div ref={alertsRef}>
        {dropsRepository && (
          <InlineAlert tone="act" live className="mt-3" title={`Posts will stop going to ${repository}`}>
            Nothing is published to GitHub Pages until you pick a repository of {chosen.login}.
          </InlineAlert>
        )}

        {error && (
          <InlineAlert tone="danger" className="mt-3">
            {error}
          </InlineAlert>
        )}
      </div>

      {(showCheckLink || showAddLink) && (
        <div className="mt-3 flex flex-col items-start gap-2 max-md:gap-0">
          {showCheckLink && (
            <button type="button" onClick={checkAgain} disabled={busy} className={LINK}>
              Check my accounts again
            </button>
          )}
          {showAddLink && (
            <button type="button" onClick={addAccount} disabled={busy} className={LINK}>
              Add another account or more repositories on GitHub
            </button>
          )}
        </div>
      )}

      <div data-modal-actions className="mt-4 flex gap-3">
        <Button variant="secondary" onClick={onClose} disabled={busy} className="self-start">
          Cancel
        </Button>
        {usable.length > 0 ? (
          <Button
            onClick={connect}
            disabled={leaving}
            disabledReason={chosen ? undefined : "Choose an account first."}
            loading={connecting}
            loadingLabel="Connecting"
            className="max-md:w-full"
          >
            Connect
          </Button>
        ) : (
          <Button onClick={checkIsMain ? checkAgain : addAccount} loading={leaving} loadingLabel="Opening GitHub">
            {checkIsMain ? "Check my accounts again" : "Add an account on GitHub"}
          </Button>
        )}
      </div>
    </Dialog>
  );
}
