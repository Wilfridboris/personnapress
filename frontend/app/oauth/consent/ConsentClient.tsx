"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AccessLevelChoice } from "@/components/agents/AccessLevelChoice";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { useRefetchOnFocus } from "@/hooks/useAgentTokens";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import {
  APP_READS_LINE,
  CREATE_TOKEN_MESSAGES,
  NEVER_LINE,
  PLAN_USE_LINE,
  VERIFY_EMAIL_FAILED,
  VERIFY_EMAIL_SENT,
  agentsPlanBlockedLine,
} from "@/lib/aiAgents";
import { AI_AGENTS_HREF } from "@/lib/aiAgentsSwitch";
import { APIError, fetchAPI } from "@/lib/api";
import { logout } from "@/lib/auth";
import { BRAND_NAME } from "@/lib/brand";
import {
  ALLOW_AGAIN,
  ALLOW_FAILED,
  APPS_FULL,
  APP_WAITS_LINE,
  CONSENT_SCREENS,
  LOAD_FAILED,
  NOT_CHECKED_TITLE,
  PAGE_CHANGED,
  STOP_LINE,
  allowFailure,
  consentApi,
  consentTitle,
  goTo,
  notCheckedBody,
  placeLabel,
  safeAddress,
  type AllowFailure,
  type ConsentReady,
  type ConsentRequest,
} from "@/lib/consent";
import { CONNECT_APP_KEY, withLoginReturn } from "@/lib/loginReturn";
import type { AgentTokenScope, RedirectPlace } from "@/lib/types";

const TITLE_ID = "consent-title";
const loginHref = () => withLoginReturn("/login", CONNECT_APP_KEY);
const LINK =
  "text-ink underline underline-offset-2 hover:text-graphite transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2";

/**
 * Allow does nothing this soon after the page appears or its window comes to
 * the front. Another site can open this page under a window of its own and
 * close that one between the two clicks of a double click.
 */
export const SETTLE_MS = 500;
/** The browser opens an app's own link only in the few seconds after a click, so the question before it is short. */
export const ASK_MS = 3000;

/** What was decided here. It stays on the page while the browser leaves, and after. */
type Done = { screen: "allowed" | "canceled"; address: string | null; place: RedirectPlace } | { screen: "expired" | "invalid" | "unsure" };

interface ScreenProps {
  title: string;
  children?: ReactNode;
}

function Screen({ title, children }: ScreenProps) {
  return (
    <>
      <PageHeader title={title} titleId={TITLE_ID} className="mb-4" />
      <div className="font-body text-sm leading-relaxed text-ink">{children}</div>
    </>
  );
}

function OverScreen({ screen }: { screen: "expired" | "invalid" | "unavailable" | "replaced" | "unsure" }) {
  const { title, body } = CONSENT_SCREENS[screen];
  return (
    <Screen title={title}>
      <p className="text-pretty">{body}</p>
      <Button variant="secondary" href="/dashboard" className="mt-6 max-md:w-full">
        Go to {BRAND_NAME}
      </Button>
    </Screen>
  );
}

interface DoneScreenProps {
  screen: "allowed" | "canceled";
  /** The way back to the app, for when the browser did not go there by itself. */
  back?: { place: RedirectPlace; go: () => void } | null;
}

/** Also shown when the page is opened again after the app connected, without the way back. */
function DoneScreen({ screen, back }: DoneScreenProps) {
  const { title, body } = CONSENT_SCREENS[screen];
  return (
    <Screen title={title}>
      <p className="text-pretty">
        {body}
        {screen === "allowed" && !back && ` ${APP_WAITS_LINE}`}
      </p>
      {back && (
        <p className="mt-6">
          {/* A button that looks like a link: an address in the page could be copied or opened twice. */}
          <button
            type="button"
            onClick={back.go}
            className={`${LINK} inline-flex min-h-11 cursor-pointer items-center text-left [overflow-wrap:anywhere]`}
          >
            {back.place.kind === "web" ? `Continue to ${back.place.host}` : "Open the app"}
          </button>
        </p>
      )}
    </Screen>
  );
}

function VerifyEmailScreen({ email }: { email: string }) {
  const [resend, setResend] = useState<"idle" | "sending" | "sent" | "failed" | "rate_limited">("idle");

  async function resendEmail() {
    setResend("sending");
    try {
      await fetchAPI("/auth/resend-verification", { method: "POST", body: JSON.stringify({ email }) });
      setResend("sent");
    } catch (err) {
      setResend(err instanceof APIError && err.status === 429 ? "rate_limited" : "failed");
    }
  }

  return (
    <Screen title={CONSENT_SCREENS.verify.title}>
      <p className="text-pretty [overflow-wrap:anywhere]">{CONSENT_SCREENS.verify.body(email)}</p>
      <Button
        variant="secondary"
        onClick={() => void resendEmail()}
        loading={resend === "sending"}
        loadingLabel="Sending"
        className="mt-6 max-md:w-full"
      >
        Resend email
      </Button>
      {resend === "sent" && (
        <InlineAlert tone="info" live className="mt-4">
          {VERIFY_EMAIL_SENT}
        </InlineAlert>
      )}
      {(resend === "failed" || resend === "rate_limited") && (
        <InlineAlert tone="danger" className="mt-4">
          {resend === "failed" ? VERIFY_EMAIL_FAILED : CREATE_TOKEN_MESSAGES.rate_limited}
        </InlineAlert>
      )}
    </Screen>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="py-3 sm:grid sm:grid-cols-[9.5rem_minmax(0,1fr)] sm:gap-x-4">
      <dt className="text-graphite">{label}</dt>
      <dd className="min-w-0 text-ink [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

interface AskScreenProps {
  asked: ConsentReady;
  /** Said above the buttons after the page had to change. */
  notice: string | null;
  onDone: (done: Done) => void;
  onProblem: (failure: "sign_in" | "changed") => void;
  /** The server took no answer: shows what became of this request, or `otherwise` when it cannot say. */
  onRefused: (otherwise: Done) => Promise<void>;
  onSwitchAccount: () => Promise<void>;
}

function AskScreen({ asked, notice, onDone, onProblem, onRefused, onSwitchAccount }: AskScreenProps) {
  const [level, setLevel] = useState<AgentTokenScope>("draft");
  const [busy, setBusy] = useState<"allow" | "cancel" | "switch" | null>(null);
  const [failure, setFailure] = useState<Extract<AllowFailure, "full" | "failed"> | null>(null);
  const [tooSoon, setTooSoon] = useState(false);
  // Two quick clicks run before a re-render, so the guard cannot read state.
  const sent = useRef(false);
  const settledAt = useRef(Number.POSITIVE_INFINITY);
  const planLine = agentsPlanBlockedLine(useSubscriptionStatus());

  useEffect(() => {
    const settle = () => {
      settledAt.current = Date.now() + SETTLE_MS;
    };
    settle();
    window.addEventListener("focus", settle);
    document.addEventListener("visibilitychange", settle);
    return () => {
      window.removeEventListener("focus", settle);
      document.removeEventListener("visibilitychange", settle);
    };
  }, []);

  function leave(screen: "allowed" | "canceled", redirectTo: unknown) {
    const address = safeAddress(redirectTo);
    onDone({ screen, address, place: asked.redirect });
    if (address) goTo(address);
  }

  async function allow() {
    if (sent.current) return;
    if (Date.now() < settledAt.current) return setTooSoon(true);
    sent.current = true;
    setTooSoon(false);
    setBusy("allow");
    setFailure(null);
    try {
      leave("allowed", (await consentApi.allow(asked, level)).redirect_to);
    } catch (err) {
      const problem = allowFailure(err);
      if (problem === "expired" || problem === "invalid") return onRefused({ screen: problem });
      if (problem === "sign_in" || problem === "changed") onProblem(problem);
      else setFailure(problem);
      sent.current = false;
      setBusy(null);
    }
  }

  async function cancel() {
    if (sent.current) return;
    sent.current = true;
    setBusy("cancel");
    try {
      leave("canceled", (await consentApi.cancel(asked)).redirect_to);
    } catch {
      // Nothing is connected without an Allow, whether or not the app hears about it. This page may be an
      // old one, though, and the same request allowed in another tab: `onRefused` looks.
      await onRefused({ screen: "canceled", address: null, place: asked.redirect });
    }
  }

  async function switchAccount() {
    if (sent.current) return;
    sent.current = true;
    setBusy("switch");
    await onSwitchAccount();
  }

  return (
    <>
      <PageHeader title={consentTitle(asked.app_name)} titleId={TITLE_ID} className="mb-6" />

      <dl className="mb-6 divide-y divide-border border-y border-border font-body text-sm leading-relaxed">
        <Fact label="Sends you back to">
          {placeLabel(asked.redirect)}
          {asked.redirect.path && <span className="block text-graphite">{asked.redirect.path}</span>}
        </Fact>
        <Fact label="Your account">
          <span className="block">{asked.email}</span>
          <button
            type="button"
            onClick={() => void switchAccount()}
            className={`${LINK} max-md:min-h-11 cursor-pointer text-left`}
          >
            Use another account
          </button>
        </Fact>
        <Fact label="Access">Every Client</Fact>
      </dl>

      <InlineAlert tone="info" title={NOT_CHECKED_TITLE} className="mb-8 [overflow-wrap:anywhere]">
        {notCheckedBody(asked.redirect)}
      </InlineAlert>

      {planLine && (
        <InlineAlert tone="info" className="mb-6">
          {planLine}
        </InlineAlert>
      )}

      <AccessLevelChoice value={level} onChange={setLevel} disabled={busy === "allow"} />
      <p className="mt-4 font-body text-sm text-ink text-pretty">{NEVER_LINE}</p>
      <p className="mt-2 font-body text-sm text-ink text-pretty">
        {APP_READS_LINE} {PLAN_USE_LINE}
      </p>

      {notice && !failure && (
        <InlineAlert tone="act" live className="mt-6">
          {notice}
        </InlineAlert>
      )}
      {failure && (
        <InlineAlert
          tone="danger"
          className="mt-6"
          action={
            failure === "full"
              ? { children: "Open AI agents", href: AI_AGENTS_HREF, target: "_blank", rel: "noopener noreferrer" }
              : undefined
          }
        >
          {failure === "full" ? APPS_FULL : ALLOW_FAILED}
        </InlineAlert>
      )}

      <div className="mt-6 flex flex-col gap-3 md:flex-row">
        <Button onClick={() => void allow()} loading={busy === "allow"} loadingLabel="Allowing" className="max-md:w-full">
          Allow
        </Button>
        <Button variant="secondary" onClick={() => void cancel()} loading={busy === "cancel"} loadingLabel="Canceling" className="max-md:w-full">
          Cancel
        </Button>
      </div>
      {/* Under the buttons, so they stay where the person is about to click. */}
      {tooSoon && (
        <InlineAlert tone="act" live className="mt-4">
          {ALLOW_AGAIN}
        </InlineAlert>
      )}
      <p className="mt-4 font-body text-sm text-graphite text-pretty">{STOP_LINE}</p>
    </>
  );
}

function LoadingScreen() {
  return (
    <SkeletonGroup label="the request" className="space-y-6">
      <Skeleton className="h-10 w-4/5" />
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-40 w-full" />
    </SkeletonGroup>
  );
}

/** The kind of page on screen. Focus moves to the H1 when it changes. */
function screenName(done: Done | null, request: ConsentRequest | undefined, failed: boolean): string {
  if (done) return done.screen;
  if (request) return request.state;
  return failed ? "failed" : "loading";
}

const REQUEST_KEY = ["consent-request"] as const;
/** Without an answer from here, what a request can have become. */
const OVER: ReadonlySet<ConsentRequest["state"]> = new Set(["connected", "expired", "replaced"]);

/** Someone decides here whether an AI app may use the account. */
export function ConsentClient() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [done, setDone] = useState<Done | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // The page is about the first request it saw. Another link opened in this browser changes the cookie, and
  // the server then answers about that one: its state is not this page's.
  const first = useRef<string | null>(null);
  async function look(): Promise<ConsentRequest> {
    const now = await consentApi.request();
    first.current ??= now.request_id ?? null;
    // Without an id the browser holds no request any more. That is what happens to an old one, too.
    const same = now.request_id === first.current || (!now.request_id && now.state === "expired");
    return first.current === null || same ? now : { state: "replaced" };
  }

  const query = useQuery<ConsentRequest>({
    queryKey: REQUEST_KEY,
    queryFn: look,
    enabled: done === null,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    networkMode: "always",
    // The email may be verified, or the account changed, in another tab.
    refetchOnWindowFocus: true,
  });
  useRefetchOnFocus(query.refetch);
  const request = query.data;

  const needsLogin = !done && (request?.state === "signed_out" || request?.state === "sign_in_again");
  useEffect(() => {
    if (needsLogin) router.replace(loginHref());
  }, [needsLogin, router]);

  const screen = screenName(done, request, query.isError);
  const lastScreen = useRef(screen);
  useEffect(() => {
    const before = lastScreen.current;
    lastScreen.current = screen;
    // The first page is read from the top like any other; only a change is announced.
    if (before !== screen && before !== "loading") document.getElementById(TITLE_ID)?.focus();
  }, [screen]);

  // The address holds a code that works once, and sending it again would end the access. So it is
  // forgotten when it was used, and when the browser left this page for the app.
  const address = done && "address" in done ? done.address : null;
  useEffect(() => {
    if (!address) return;
    const forget = () => setDone((now) => (now && "address" in now ? { ...now, address: null } : now));
    const hidden = () => {
      if (document.visibilityState === "hidden") forget();
    };
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pagehide", forget);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pagehide", forget);
    };
  }, [address]);

  async function showWhatBecame(otherwise: Done) {
    const now = await look().catch(() => null);
    if (now && OVER.has(now.state)) queryClient.setQueryData(REQUEST_KEY, now);
    else setDone(!now && otherwise.screen === "canceled" ? { screen: "unsure" } : otherwise);
  }

  /**
   * The app may have opened by itself beside this page and used the code, and a second use ends its access.
   * An answered request is "expired" until the app has fetched its tokens, and "connected" from then on.
   */
  async function codeIsUnused(): Promise<boolean> {
    const late = new Promise<null>((resolve) => setTimeout(resolve, ASK_MS, null));
    const now = await Promise.race([look().catch(() => null), late]);
    return now?.state === "expired" && !!now.request_id && document.visibilityState !== "hidden";
  }

  async function switchAccount() {
    // The login page opens for this key also when signing out did not work.
    await logout({ push: () => {} }).catch(() => {});
    router.push(loginHref());
  }

  if (done) {
    if (!("address" in done)) return <OverScreen screen={done.screen} />;
    const go = async () => {
      if (!address) return;
      setDone({ ...done, address: null });
      if (done.screen === "canceled" || (await codeIsUnused())) goTo(address);
      // The button is gone, and the text now says what to do.
      else document.getElementById(TITLE_ID)?.focus();
    };
    return <DoneScreen screen={done.screen} back={address ? { place: done.place, go: () => void go() } : null} />;
  }
  if (!request) {
    if (!query.isError) return <LoadingScreen />;
    return (
      <Screen title="Connect an AI app">
        <InlineAlert
          tone="danger"
          action={{ children: "Try again", onClick: () => void query.refetch(), loading: query.isFetching }}
        >
          {LOAD_FAILED}
        </InlineAlert>
      </Screen>
    );
  }
  switch (request.state) {
    case "ready":
      return (
        <AskScreen
          // Another request or account starts over, at Draft only.
          key={`${request.request_id} ${request.email}`}
          asked={request}
          notice={notice}
          onDone={setDone}
          onProblem={(failure) => {
            if (failure === "sign_in") return router.replace(loginHref());
            setNotice(PAGE_CHANGED);
            void query.refetch();
          }}
          onRefused={showWhatBecame}
          onSwitchAccount={switchAccount}
        />
      );
    case "signed_out":
    case "sign_in_again":
      return <LoadingScreen />;
    case "connected":
      return <DoneScreen screen="allowed" />;
    case "verify_email":
      return <VerifyEmailScreen email={request.email} />;
    case "finish_setup":
      return (
        <Screen title={CONSENT_SCREENS.setup.title}>
          <p className="text-pretty">{CONSENT_SCREENS.setup.body}</p>
          <Button href="/onboarding" className="mt-6 max-md:w-full">
            Continue setup
          </Button>
        </Screen>
      );
    default:
      return <OverScreen screen={request.state} />;
  }
}
