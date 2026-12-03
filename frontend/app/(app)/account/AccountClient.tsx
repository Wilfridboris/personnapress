"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, RotateCw, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { SubscriptionStatusBadge } from "@/components/ui/SubscriptionStatusBadge";
import { accountApi, fetchAPI, subscriptionsApi, APIError } from "@/lib/api";
import { logout } from "@/lib/auth";
import type { SubscriptionInfo } from "@/lib/types";
import { PlanPickerClient } from "./PlanPickerClient";

const UNLIMITED_SENTINEL = 999_999;
const fmtLimit = (n: number) => (n >= UNLIMITED_SENTINEL ? "Unlimited" : String(n));

export const DELETE_ACCOUNT_DESCRIPTION =
  "Delete your account and everything in it: clients, content, connections, files and scheduled posts. Posts already published on other platforms stay there. Any paid subscription is cancelled now with no refund. This cannot be undone.";
const DELETED_LOGIN_PATH = "/login?deleted=1";

/** The server's redirect when it is a same-origin login path, else the login notice. */
export function safeDeletedRedirect(url: unknown): string {
  if (typeof url === "string" && /^\/login(?:[?#]|$)/.test(url)) return url;
  return DELETED_LOGIN_PATH;
}

const RATE_LIMITED_MESSAGE = "Too many attempts. Wait a minute and try again.";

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
  const status = subscription.status as "trialing" | "active" | "canceled" | "past_due" | "trial_expired";

  return (
    <>
      <section>
        <p className={`${SECTION_LABEL} mb-2`}>Current plan</p>
        <div className="flex items-center gap-3">
          <span className="font-body font-medium text-ink">{tierLabel}</span>
          <SubscriptionStatusBadge status={status} />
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

export function AccountClient() {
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
    subscription?.status === "trialing" || subscription?.status === "trial_expired";
  const emailMatches = sameEmail(confirmEmail, me?.email);
  const needsPassword = Boolean(me?.has_password);
  const canConfirm = emailMatches && (!needsPassword || confirmPassword.length > 0);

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
      <h1 className="font-display text-3xl text-ink">Account</h1>
      {me && (
        <p className="font-body text-sm text-graphite mt-2">
          Signed in as <span className="text-ink">{me.email}</span>
        </p>
      )}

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
            <PlanPickerClient currentTier={subscription.plan_tier} />
          ) : (
            <Button
              variant="primary"
              onClick={handleManageSubscription}
              disabled={portalLoading}
              className="w-full"
            >
              {portalLoading ? "Loading..." : "Manage subscription"}
            </Button>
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
