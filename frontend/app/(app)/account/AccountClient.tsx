"use client";

import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type FormEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CreditCard, Download, LogOut, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { PageHeader } from "@/components/ui/PageHeader";
import { accountApi, fetchAPI, subscriptionsApi, APIError } from "@/lib/api";
import { logout } from "@/lib/auth";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { AI_AGENTS_ID, BILLING_ID, CHOOSE_PLAN_HREF, CHOOSE_PLAN_ID, PROFILE_ID } from "@/lib/plans/links";
import type { SubscriptionInfo, SubscriptionStatus } from "@/lib/types";
import { AiAgentsSummary } from "./AiAgentsSummary";
import { ChangePasswordForm } from "./ChangePasswordForm";
import { PlanPickerClient } from "./PlanPickerClient";
import { PlanUsage } from "./PlanUsage";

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
  "Download a copy of your account, clients, campaigns, articles, week plans, transcripts and clips as a JSON file. Images, videos and documents are included as links. Recording audio and uploaded brand files are not included.";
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

function errorMessage(err: unknown): string {
  if (err instanceof APIError && err.status === 429) return RATE_LIMITED_MESSAGE;
  if (err instanceof Error && err.message) return err.message;
  return "Something went wrong.";
}

export const GOOGLE_ONLY_MESSAGE = "You sign in with Google.";
export const DELETE_DATA_CONSEQUENCE = "Every Client, Campaign and connection";
export const DELETE_STRIPE_CONSEQUENCE = "Your plan is canceled in Stripe";
export const SET_PASSWORD_HREF = "/forgot-password";
const DELETE_DIALOG_DESCRIPTION = "Posts already published on other platforms stay there.";
export const NO_BILLING_MESSAGE = "No billing yet. You add a payment method when you choose a plan.";
export const PORTAL_FAILED_MESSAGE = "The billing page did not open. Try again.";

/**
 * Where each status sends the user. Every status is listed once, so the plan
 * picker and Billing always agree. Statuses with a Stripe subscription get
 * "Manage billing"; the rest have no payment method yet. Unknown statuses fall
 * back to the picker and the portal (it may still open).
 */
const STATUS_PLACES: Record<SubscriptionStatus, { picker: boolean; billing: boolean; paid: boolean }> = {
  trialing: { picker: true, billing: false, paid: false },
  trial_expired: { picker: true, billing: false, paid: false },
  active: { picker: false, billing: true, paid: true },
  past_due: { picker: false, billing: true, paid: true },
  unpaid: { picker: false, billing: true, paid: true },
  canceled: { picker: true, billing: true, paid: true },
  incomplete: { picker: true, billing: true, paid: false },
  incomplete_expired: { picker: true, billing: true, paid: false },
  paused: { picker: true, billing: true, paid: false },
};

export function statusPlaces(status: string | undefined): { picker: boolean; billing: boolean; paid: boolean } {
  if (status && status in STATUS_PLACES) return STATUS_PLACES[status as SubscriptionStatus];
  return { picker: true, billing: true, paid: false };
}

function sameEmail(typed: string, actual: string | undefined): boolean {
  return Boolean(actual) && typed.trim().toLowerCase() === actual!.trim().toLowerCase();
}

const SECTION_IDS = [PROFILE_ID, AI_AGENTS_ID, CHOOSE_PLAN_ID, BILLING_ID] as const;
type SectionId = (typeof SECTION_IDS)[number];

function isSectionId(value: string): value is SectionId {
  return (SECTION_IDS as readonly string[]).includes(value);
}

function subscribeHash(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

const readHash = () => window.location.hash;
const readServerHash = () => "";

function headingId(id: SectionId): string {
  return `${id}-heading`;
}

/** Scroll a section into view and focus its H2. False when it is not rendered yet. */
function focusSection(id: SectionId): boolean {
  const target = document.getElementById(id);
  if (!target) return false;
  target.scrollIntoView();
  document.getElementById(headingId(id))?.focus({ preventScroll: true });
  return true;
}

interface AccountSectionProps {
  id: SectionId;
  title: string;
  children: ReactNode;
}

/** One Account section: an anchor target with an H2 that takes focus when the URL points at it. */
function AccountSection({ id, title, children }: AccountSectionProps) {
  return (
    <section id={id} aria-labelledby={headingId(id)} className="scroll-mt-16 md:scroll-mt-0">
      <h2
        id={headingId(id)}
        tabIndex={-1}
        className="mb-6 font-display text-2xl font-bold leading-[1.2] text-ink"
      >
        {title}
      </h2>
      {children}
    </section>
  );
}

function SubHeading({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h3 id={id} className="mb-2 font-body text-base font-semibold text-ink">
      {children}
    </h3>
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
  const [portalOpening, setPortalOpening] = useState<"plan" | "billing" | null>(null);
  const [portalError, setPortalError] = useState<{ source: "plan" | "billing"; message: string } | null>(null);
  const portalInFlight = useRef(false);
  const [logoutLoading, setLogoutLoading] = useState(false);

  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirmPassword, setConfirmPassword] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement>(null);
  // Enter plus a click must send one request only.
  const deleteInFlight = useRef(false);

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
  // The plan section is rendered (plan or its error) once the request settles.
  const planSettled = !planQuery.isPending;
  const places = statusPlaces(subscription?.status);
  const showPlanPicker = Boolean(subscription) && places.picker;
  // Unknown plan (the request failed): offer the portal anyway, it may open.
  const showBilling = !subscription || places.billing;
  // Without a known plan, say it may be canceled rather than leave it out.
  const deleteConsequences =
    !subscription || places.paid
      ? [DELETE_DATA_CONSEQUENCE, DELETE_STRIPE_CONSEQUENCE]
      : [DELETE_DATA_CONSEQUENCE];
  const needsPassword = Boolean(me?.has_password);
  const canConfirm =
    sameEmail(confirmEmail, me?.email) && (!needsPassword || confirmPassword.length > 0);

  // Links to /account#profile, #choose-plan or #billing land before the
  // sections have their data, so the browser's own jump finds the wrong
  // place. Once the section is ready, scroll to it and focus its H2.
  const hash = useSyncExternalStore(subscribeHash, readHash, readServerHash);
  const handledHash = useRef<string | null>(null);
  const landing = useRef<{ id: SectionId; scrollY: number } | null>(null);
  const profileReady = !meQuery.isPending;
  useEffect(() => {
    const id = hash.slice(1);
    if (!isSectionId(id) || handledHash.current === hash) return;
    // AI agents sits under Profile, so it lands right once Profile has its height.
    const ready = id === PROFILE_ID || id === AI_AGENTS_ID ? profileReady : planSettled;
    if (!ready) return;
    if (!focusSection(id)) return;
    handledHash.current = hash;
    landing.current = { id, scrollY: window.scrollY };
  }, [hash, profileReady, planSettled]);

  // The AI agents line can come in after the landing and push the sections
  // under it down. Most browsers hold the place on their own; where the page
  // has not moved at all since, land once more.
  function landAgain() {
    const last = landing.current;
    landing.current = null;
    if (!last || (last.id !== CHOOSE_PLAN_ID && last.id !== BILLING_ID)) return;
    if (window.scrollY !== last.scrollY || document.activeElement?.id !== headingId(last.id)) return;
    focusSection(last.id);
  }

  /** In-page "See plans": Next's Link does not fire hashchange, so move there here. */
  function goToSection(e: MouseEvent<HTMLElement>, id: SectionId) {
    e.preventDefault();
    window.history.pushState(null, "", `#${id}`);
    handledHash.current = `#${id}`;
    focusSection(id);
  }

  async function openPortal(source: "plan" | "billing") {
    if (portalInFlight.current) return;
    portalInFlight.current = true;
    setPortalOpening(source);
    setPortalError(null);
    try {
      const data = await fetchAPI<{ portal_url: string }>("/subscriptions/portal", { method: "POST" });
      window.location.href = data.portal_url;
    } catch (err) {
      const message = err instanceof APIError && err.status === 429 ? RATE_LIMITED_MESSAGE : PORTAL_FAILED_MESSAGE;
      setPortalError({ source, message });
    } finally {
      setPortalOpening(null);
      portalInFlight.current = false;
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
    setConfirmPassword("");
    setConfirmEmail("");
    setDeleteError(null);
    setDeleteOpen(true);
  }

  function closeDelete() {
    if (deleting) return;
    setDeleteOpen(false);
  }

  function submitDelete(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    void handleDelete();
  }

  async function handleDelete() {
    // The dialog keeps Delete disabled until the email is typed.
    if (!me || !canConfirm || deleteInFlight.current) return;
    deleteInFlight.current = true;
    setDeleting(true);
    setDeleteError(null);
    try {
      const data = await accountApi.deleteAccount(me.email, needsPassword ? confirmPassword : null);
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

  function portalAlert(source: "plan" | "billing") {
    if (portalError?.source !== source) return null;
    return (
      <InlineAlert tone="danger" className="mb-4">
        {portalError.message}
      </InlineAlert>
    );
  }

  return (
    <>
      <PageHeader title="Account" />

      <div className="space-y-12">
        <AccountSection id={PROFILE_ID} title="Profile">
          {meQuery.isPending ? (
            <div aria-busy="true" aria-label="Loading your profile" className="space-y-3">
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-4 w-32" />
            </div>
          ) : meQuery.isError || !me ? (
            <InlineAlert
              tone="danger"
              action={{ children: "Try again", onClick: () => void meQuery.refetch(), loading: meQuery.isFetching }}
            >
              We could not load your account.
            </InlineAlert>
          ) : (
            <div className="space-y-8">
              <dl>
                <dt className="font-body text-label text-graphite">Email</dt>
                <dd className="mt-1 font-body text-base text-ink [overflow-wrap:anywhere]">{me.email}</dd>
              </dl>

              {me.has_password ? (
                <ChangePasswordForm />
              ) : (
                <div>
                  <SubHeading id="change-password-heading">Password</SubHeading>
                  <p className="font-body text-sm text-graphite">
                    {GOOGLE_ONLY_MESSAGE}{" "}
                    <Link
                      href={SET_PASSWORD_HREF}
                      className="text-ink underline underline-offset-2 hover:no-underline"
                    >
                      Set a password
                    </Link>
                  </p>
                </div>
              )}
            </div>
          )}

          <div className="mt-8 space-y-8">
            <section aria-labelledby="export-data-heading">
              <SubHeading id="export-data-heading">Export data</SubHeading>
              <p className="mb-4 max-w-prose font-body text-sm text-graphite text-pretty">{EXPORT_DESCRIPTION}</p>
              {exportError && (
                <InlineAlert tone="danger" className="mb-4">
                  {exportError}
                </InlineAlert>
              )}
              {/* Always rendered so screen readers announce the text when it appears. */}
              <p role="status" className={exportStarted ? "mb-4 font-body text-sm text-graphite" : undefined}>
                {exportStarted ? EXPORT_STARTED_MESSAGE : ""}
              </p>
              <Button
                variant="secondary"
                onClick={handleExport}
                loading={exporting}
                loadingLabel="Preparing"
                iconStart={Download}
              >
                Export my data
              </Button>
            </section>

            <section aria-labelledby="delete-account-heading">
              <SubHeading id="delete-account-heading">Delete account</SubHeading>
              <p className="mb-4 max-w-prose font-body text-sm text-graphite text-pretty">
                {DELETE_ACCOUNT_DESCRIPTION}
              </p>
              <Button
                ref={deleteTriggerRef}
                variant="danger"
                onClick={openDelete}
                disabled={!me}
                iconStart={Trash2}
              >
                Delete account
              </Button>
            </section>

            <div>
              <Button variant="secondary" onClick={handleLogout} loading={logoutLoading} iconStart={LogOut}>
                Log out
              </Button>
            </div>
          </div>
        </AccountSection>

        <hr className="border-border" />

        {aiAgentsEnabled() && (
          <>
            <AccountSection id={AI_AGENTS_ID} title="AI agents">
              <AiAgentsSummary onSettled={landAgain} />
            </AccountSection>

            <hr className="border-border" />
          </>
        )}

        <AccountSection id={CHOOSE_PLAN_ID} title="Plan and usage">
          {planQuery.isPending ? (
            <div aria-busy="true" aria-label="Loading your plan" className="space-y-3">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-4 w-40" />
            </div>
          ) : planQuery.isError || !subscription ? (
            <InlineAlert
              tone="danger"
              action={{
                children: "Try again",
                onClick: () => void planQuery.refetch(),
                loading: planQuery.isFetching,
              }}
            >
              We could not load your plan.
            </InlineAlert>
          ) : (
            <div className="space-y-8">
              <PlanUsage subscription={subscription} />
              {showPlanPicker ? (
                <PlanPickerClient
                  // Only a trial marks its tier ("Current trial" or "Trial ended").
                  currentTier={
                    subscription.status === "trialing" || subscription.status === "trial_expired"
                      ? subscription.plan_tier
                      : null
                  }
                  trialEnded={subscription.status === "trial_expired"}
                />
              ) : (
                <div>
                  {portalAlert("plan")}
                  <Button
                    variant="primary"
                    onClick={() => void openPortal("plan")}
                    loading={portalOpening === "plan"}
                    loadingLabel="Opening"
                    disabled={portalOpening !== null && portalOpening !== "plan"}
                  >
                    Change plan
                  </Button>
                </div>
              )}
            </div>
          )}
        </AccountSection>

        <hr className="border-border" />

        <AccountSection id={BILLING_ID} title="Billing">
          {planQuery.isPending ? (
            <div aria-busy="true" aria-label="Loading billing" className="space-y-3">
              <Skeleton className="h-4 w-48" />
            </div>
          ) : showBilling ? (
            <div>
              <p className="mb-4 max-w-prose font-body text-sm text-graphite">
                Payment details and invoices open in Stripe.
              </p>
              {portalAlert("billing")}
              <Button
                variant="secondary"
                onClick={() => void openPortal("billing")}
                loading={portalOpening === "billing"}
                loadingLabel="Opening"
                disabled={portalOpening !== null && portalOpening !== "billing"}
                iconStart={CreditCard}
              >
                Manage billing
              </Button>
            </div>
          ) : (
            <div>
              <p className="mb-4 font-body text-sm text-graphite">{NO_BILLING_MESSAGE}</p>
              <Button
                variant="secondary"
                href={CHOOSE_PLAN_HREF}
                onClick={(e) => goToSection(e, CHOOSE_PLAN_ID)}
              >
                See plans
              </Button>
            </div>
          )}
        </AccountSection>
      </div>

      <ConfirmDialog
        isOpen={deleteOpen}
        onClose={closeDelete}
        onConfirm={() => void handleDelete()}
        title="Delete your account?"
        description={DELETE_DIALOG_DESCRIPTION}
        consequences={deleteConsequences}
        irreversible
        tone="danger"
        confirmLabel="Delete account"
        loadingLabel="Deleting"
        isLoading={deleting}
        confirmDisabled={!canConfirm}
        triggerRef={deleteTriggerRef}
        error={deleteError}
      >
        {/* Enter confirms once the email (any case) and password are given. */}
        <form noValidate onSubmit={submitDelete} className="mb-6 space-y-5">
          <Field id="delete-confirm-email" label="Type your email to confirm" hint={me?.email}>
            <Input
              type="email"
              autoComplete="off"
              spellCheck={false}
              value={confirmEmail}
              onChange={(e) => setConfirmEmail(e.target.value)}
              disabled={deleting}
            />
          </Field>
          {needsPassword && (
            <Field id="delete-confirm-password" label="Password">
              <Input
                type="password"
                autoComplete="current-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                disabled={deleting}
                maxLength={128}
              />
            </Field>
          )}
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </form>
      </ConfirmDialog>
    </>
  );
}
