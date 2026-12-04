"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, RotateCw, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { accountApi, fetchAPI, subscriptionsApi, APIError } from "@/lib/api";
import { logout } from "@/lib/auth";
import { CHOOSE_PLAN_ID } from "@/lib/plans/links";
import { isUnlimited } from "@/lib/plans/limits";
import { subscriptionDisplayStatus } from "@/lib/status";
import type { SubscriptionInfo } from "@/lib/types";
import { PlanPickerClient } from "./PlanPickerClient";

const fmtLimit = (n: number) => (isUnlimited(n) ? "Unlimited" : String(n));

export const DELETE_ACCOUNT_DESCRIPTION =
  "Delete your account and everything in it: clients, content, connections, files and scheduled posts. Posts already published on other platforms stay there. Any paid subscription is cancelled now with no refund. This cannot be undone.";
const DELETED_LOGIN_PATH = "/login?deleted=1";

/** The server's redirect when it is a same-origin login path, else the login notice. */
export function safeDeletedRedirect(url: unknown): string {
  if (typeof url === "string" && /^\/login(?:[?#]|$)/.test(url)) return url;
  return DELETED_LOGIN_PATH;
}

const RATE_LIMITED_MESSAGE = "Too many attempts. Wait a minute and try again.";

export const EXPORT_DESCRIPTION =
  "Download a copy of your account, clients, campaigns, articles, plans, transcripts and clips as a JSON file. Images, videos and documents are included as links. Recording audio and uploaded brand files are not included.";
export const EXPORT_FAILED_MESSAGE = "We could not prepare your export. Try again.";
export const EXPORT_RATE_LIMITED_MESSAGE = "Too many exports. Try again in an hour.";

export const EXPORT_STARTED_MESSAGE = "Your download has started.";
/** How long the object URL stays alive after the click, so every browser can start the download. */
export const EXPORT_REVOKE_DELAY_MS = 1000;
const LOGIN_PATH = "/login";

/** `personnapress-export-YYYY-MM-DD.json` for the UTC date (the same name the server sends). */
export function exportFileName(now: Date = new Date()): string {
  return `personnapress-export-${now.toISOString().slice(0, 10)}.json`;
}

function exportErrorMessage(err: unknown): string {
  if (err instanceof APIError && err.status === 429) return EXPORT_RATE_LIMITED_MESSAGE;
  return EXPORT_FAILED_MESSAGE;
}

function sameEmail(typed: string, actual: string | undefined): boolean {
  return Boolean(actual) && typed.trim().toLowerCase() === actual!.trim().toLowerCase();
}

function errorMessage(err: unknown): string {
  if (err instanceof APIError && err.status === 429) return RATE_LIMITED_MESSAGE;
  if (err instanceof Error && err.message) return err.message;
  return "Something went wrong.";
}

const SECTION_LABEL = "font-body text-xs font-medium uppercase tracking-[0.08em] text-graphite";

function PlanDetails({ subscription }: { subscription: SubscriptionInfo }) {
  const cycleEnd = subscription.billing_cycle_end ? new Date(subscription.billing_cycle_end) : null;
  const renewalDate =
    cycleEnd && !Number.isNaN(cycleEnd.getTime())
      ? new Intl.DateTimeFormat(undefined, { month: "long", day: "numeric", year: "numeric" }).format(cycleEnd)
      : null;
  const tierLabel = subscription.plan_tier.charAt(0).toUpperCase() + subscription.plan_tier.slice(1);
  const status = subscriptionDisplayStatus(subscription);

  return (
    <>
      <section>
        <p className={`${SECTION_LABEL} mb-2`}>Current plan</p>
        <div className="flex items-center gap-3">
          <span className="font-body font-medium text-ink">{tierLabel}</span>
          <StatusBadge domain="subscription" status={status.key} detail={status.detail} />
        </div>
      </section>

      <hr className="border-border my-6" />

      <section>
        <p className={`${SECTION_LABEL} mb-3`}>This billing cycle</p>
        <div className="space-y-1">
          <p className="font-body text-sm text-graphite">
            Campaigns: {subscription.campaigns_used} / {fmtLimit(subscription.plan_limits.campaigns)}
          </p>
          <p className="font-body text-sm text-graphite">
            Roadmaps: {subscription.roadmaps_used} / {fmtLimit(subscription.plan_limits.roadmaps)}
          </p>
          <p className="font-body text-sm text-graphite">
            Clients: {subscription.clients_count} / {fmtLimit(subscription.plan_limits.clients)}
          </p>
          <p className="font-body text-sm text-graphite">
            Image generations: {subscription.image_gen_used} / {fmtLimit(subscription.plan_limits.image_gens)}
          </p>
        </div>
        {renewalDate && <p className="font-body text-sm text-graphite mt-3">Renews {renewalDate}</p>}
      </section>
    </>
  );
}

interface AccountClientProps {
  /** Injected in tests. */
  createObjectUrl?: (blob: Blob) => string;
  revokeObjectUrl?: (url: string) => void;
}

export function AccountClient({
  createObjectUrl = (b) => URL.createObjectURL(b),
  revokeObjectUrl = (u) => URL.revokeObjectURL(u),
}: AccountClientProps = {}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [portalLoading, setPortalLoading] = useState(false);
  const [logoutLoading, setLogoutLoading] = useState(false);
  const [error, setError] = useState("");

  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirmEmail, setConfirmEmail] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement>(null);
  // Enter plus a click must send one request only.
  const deleteInFlight = useRef(false);
  const emailInputRef = useRef<HTMLInputElement>(null);

  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportStarted, setExportStarted] = useState(false);
  const exportInFlight = useRef(false);

  const planQuery = useQuery<SubscriptionInfo>({
    queryKey: ["subscription"],
    queryFn: () => subscriptionsApi.getMe(),
    staleTime: 60_000,
    retry: false,
  });
  const meQuery = useQuery({
    queryKey: ["account-me"],
    queryFn: () => accountApi.getMe(),
    staleTime: 60_000,
    retry: false,
  });

  const subscription = planQuery.data;
  const me = meQuery.data;
  const showPlanPicker =
    subscription?.status === "trialing" ||
    subscription?.status === "trial_expired" ||
    subscription?.status === "canceled";
  // Mirrors the render below: the #choose-plan block exists only in this state.
  const planBlockShown = !planQuery.isPending && !planQuery.isError && Boolean(subscription);
  const emailMatches = sameEmail(confirmEmail, me?.email);
  const needsPassword = Boolean(me?.has_password);
  const canConfirm = emailMatches && (!needsPassword || confirmPassword.length > 0);

  // Upgrade links land on #choose-plan, which only renders once the plan loads,
  // so the browser's own jump to the hash finds nothing. Scroll to it then.
  const scrolledToPlan = useRef(false);
  useEffect(() => {
    if (!planBlockShown || scrolledToPlan.current) return;
    if (window.location.hash !== `#${CHOOSE_PLAN_ID}`) return;
    const target = document.getElementById(CHOOSE_PLAN_ID);
    if (!target) return;
    scrolledToPlan.current = true;
    target.scrollIntoView();
  }, [planBlockShown]);

  async function handleManageSubscription() {
    setPortalLoading(true);
    setError("");
    try {
      const data = await fetchAPI<{ portal_url: string }>("/subscriptions/portal", {
        method: "POST",
      });
      window.location.href = data.portal_url;
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPortalLoading(false);
    }
  }

  async function handleLogout() {
    setLogoutLoading(true);
    try {
      await logout(router);
    } catch {
      // A failed logout request must not block the UI.
    } finally {
      setLogoutLoading(false);
    }
  }

  async function handleExport() {
    if (exportInFlight.current) return;
    exportInFlight.current = true;
    setExporting(true);
    setExportError(null);
    setExportStarted(false);
    try {
      const blob = await accountApi.exportData();
      const url = createObjectUrl(blob);
      try {
        const link = document.createElement("a");
        link.href = url;
        link.download = exportFileName();
        document.body.appendChild(link);
        link.click();
        link.remove();
      } finally {
        // Revoking right after the click can cancel the download in some browsers.
        setTimeout(() => revokeObjectUrl(url), EXPORT_REVOKE_DELAY_MS);
      }
      setExportStarted(true);
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        // Expired session: log in again, as for any other request.
        router.replace(LOGIN_PATH);
        return;
      }
      setExportError(exportErrorMessage(err));
    } finally {
      setExporting(false);
      exportInFlight.current = false;
    }
  }

  function openDelete() {
    setConfirmEmail("");
    setConfirmPassword("");
    setDeleteError(null);
    setDeleteOpen(true);
  }

  function closeDelete() {
    if (deleting) return;
    setDeleteOpen(false);
  }

  async function handleDelete() {
    if (!canConfirm || deleteInFlight.current) return;
    deleteInFlight.current = true;
    setDeleting(true);
    setDeleteError(null);
    try {
      const data = await accountApi.deleteAccount(confirmEmail.trim(), needsPassword ? confirmPassword : null);
      // Navigate first: cleared queries could refetch with no cookie, and a
      // 401 redirect would drop the notice.
      router.replace(safeDeletedRedirect(data?.redirect_url));
      queryClient.clear();
    } catch (err) {
      setDeleteError(errorMessage(err));
      setDeleting(false);
      deleteInFlight.current = false;
    }
  }

  return (
    <>
      <PageHeader
        title="Account"
        className="mb-0"
        meta={
          me ? (
            <p className="font-body text-sm">
              Signed in as <span className="text-ink">{me.email}</span>
            </p>
          ) : undefined
        }
      />

      <hr className="border-border my-6" />

      {planQuery.isPending ? (
        <div aria-busy="true" aria-label="Loading your plan" className="space-y-3">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-4 w-40" />
        </div>
      ) : planQuery.isError || !subscription ? (
        <section className="flex flex-wrap items-center gap-3" role="alert">
          <AlertTriangle className="size-4 text-danger shrink-0" aria-hidden="true" />
          <p className="font-body text-sm text-ink">We could not load your plan.</p>
          <Button
            variant="secondary"
            onClick={() => planQuery.refetch()}
            disabled={planQuery.isFetching}
          >
            <RotateCw className="size-4" aria-hidden="true" />
            {planQuery.isFetching ? "Loading..." : "Try again"}
          </Button>
        </section>
      ) : (
        <>
          <PlanDetails subscription={subscription} />

          <hr className="border-border my-6" />

          {!showPlanPicker && error && (
            <p role="alert" className="font-body text-sm text-danger mb-4">
              {error}
            </p>
          )}

          {showPlanPicker ? (
            <PlanPickerClient
              currentTier={subscription.status === "canceled" ? null : subscription.plan_tier}
              trialEnded={subscription.status === "trial_expired"}
            />
          ) : (
            <div id={CHOOSE_PLAN_ID} className="scroll-mt-16 md:scroll-mt-0">
              <Button
                variant="primary"
                onClick={handleManageSubscription}
                disabled={portalLoading}
                className="w-full"
              >
                {portalLoading ? "Loading..." : "Change plan"}
              </Button>
            </div>
          )}
        </>
      )}

      <hr className="border-border my-6" />

      <Button
        variant="secondary"
        onClick={handleLogout}
        disabled={logoutLoading}
        className="w-full"
      >
        {logoutLoading ? "Logging out..." : "Log out"}
      </Button>

      <hr className="border-border my-6" />

      <Link
        href="/account/support"
        className="font-body text-sm text-graphite underline underline-offset-2 hover:text-ink transition-colors"
      >
        Help &amp; Support
      </Link>

      <hr className="border-border my-6" />

      <section aria-labelledby="export-data-heading">
        <h2 id="export-data-heading" className={`${SECTION_LABEL} mb-2`}>
          Your data
        </h2>
        <p className="font-body text-sm text-graphite mb-4 text-pretty">{EXPORT_DESCRIPTION}</p>
        {exportError && (
          <p role="alert" className="font-body text-sm text-danger mb-4">
            {exportError}
          </p>
        )}
        {/* Always rendered so screen readers announce the text when it appears. */}
        <p role="status" className={exportStarted ? "font-body text-sm text-graphite mb-4" : undefined}>
          {exportStarted ? EXPORT_STARTED_MESSAGE : ""}
        </p>
        <Button variant="secondary" onClick={handleExport} disabled={exporting} aria-busy={exporting}>
          <Download className="size-4" aria-hidden="true" />
          {exporting ? "Preparing..." : "Export my data"}
        </Button>
      </section>

      <hr className="border-border my-6" />

      <section aria-labelledby="delete-account-heading">
        <h2 id="delete-account-heading" className={`${SECTION_LABEL} mb-2`}>
          Delete account
        </h2>
        <p className="font-body text-sm text-graphite mb-4 text-pretty">{DELETE_ACCOUNT_DESCRIPTION}</p>
        {meQuery.isError && (
          <p role="alert" className="font-body text-sm text-danger mb-4">
            We could not load your account.{" "}
            <button
              type="button"
              onClick={() => meQuery.refetch()}
              className="underline underline-offset-2 hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
            >
              Try again
            </button>
          </p>
        )}
        <Button
          ref={deleteTriggerRef}
          variant="danger"
          onClick={openDelete}
          disabled={!me}
        >
          <Trash2 className="size-4" aria-hidden="true" />
          Delete account
        </Button>
      </section>

      <ConfirmModal
        isOpen={deleteOpen}
        onClose={closeDelete}
        onConfirm={handleDelete}
        title="Delete your account?"
        description={DELETE_ACCOUNT_DESCRIPTION}
        confirmLabel="Delete account"
        loadingLabel="Deleting..."
        confirmVariant="danger"
        isLoading={deleting}
        confirmDisabled={!canConfirm}
        triggerRef={deleteTriggerRef}
        initialFocusRef={emailInputRef}
        error={deleteError}
      >
        <form
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void handleDelete();
          }}
          className="space-y-5 mb-6"
        >
          <div>
            <label htmlFor="delete-confirm-email" className="block text-sm text-ink mb-1">
              Type your email to confirm
            </label>
            <Input
              ref={emailInputRef}
              id="delete-confirm-email"
              type="email"
              autoComplete="off"
              value={confirmEmail}
              onChange={(e) => setConfirmEmail(e.target.value)}
              disabled={deleting}
            />
          </div>
          {needsPassword && (
            <div>
              <label htmlFor="delete-confirm-password" className="block text-sm text-ink mb-1">
                Password
              </label>
              <Input
                id="delete-confirm-password"
                type="password"
                autoComplete="current-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                disabled={deleting}
                maxLength={128}
              />
            </div>
          )}
          {/* Enter submits; the visible buttons live in the dialog's action bar. */}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </form>
      </ConfirmModal>
    </>
  );
}
