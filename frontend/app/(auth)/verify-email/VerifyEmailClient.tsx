"use client";

import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { withLoginReturn } from "@/lib/loginReturn";
import { readSignupEmail, serverSignupEmail, storeSignupEmail, subscribeSignupEmail } from "@/lib/signupEmail";
import { AlreadyConfirmed } from "./AlreadyConfirmed";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const RESEND_COOLDOWN_MS = 60_000;

type Outcome = "idle" | "sent" | "rate_limited" | "error";

interface Props {
  email?: string;
  returnKey?: string;
  /** No link was sent just now (the last one no longer works): ask for the address, filled in when it is known. */
  askFirst?: boolean;
}

/**
 * "Check your inbox" after sign-up. The address comes from `?email=` (older
 * links) or from sessionStorage (the sign-up form). Without one, it asks for it
 * and never says that a link went out: the server does not tell whether one did.
 */
export function VerifyEmailClient({ email: queryEmail, returnKey, askFirst = false }: Props) {
  const storedEmail = useSyncExternalStore(subscribeSignupEmail, readSignupEmail, serverSignupEmail);
  // An empty or blank `?email=` falls back to the address kept by the sign-up form.
  const knownEmail = (queryEmail?.trim() || storedEmail).trim();
  // The address a new link was asked for on this page, null while the form shows.
  const [askedEmail, setAskedEmail] = useState<string | null>(null);
  const address = askedEmail ?? (askFirst ? "" : knownEmail);

  // null until something is typed: the field starts with the known address.
  const [typed, setTyped] = useState<string | null>(null);
  const typedEmail = typed ?? knownEmail;
  const [typedError, setTypedError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>("idle");
  const [cooldownUntil, setCooldownUntil] = useState(0);
  const [now, setNow] = useState(0);
  const [cooldownNotice, setCooldownNotice] = useState("");
  // Two quick clicks run before a re-render, so the guard cannot read state.
  const sendingRef = useRef(false);
  const typedRef = useRef<HTMLInputElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const moveFocus = useRef(false);

  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    headingRef.current?.focus();
  }, [askedEmail]);

  const secondsLeft = Math.max(0, Math.ceil((cooldownUntil - now) / 1000));
  const coolingDown = secondsLeft > 0;

  // Tick once a second while the cooldown runs; the button label shows the time.
  useEffect(() => {
    if (cooldownUntil === 0) return;
    const id = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t >= cooldownUntil) {
        window.clearInterval(id);
        setCooldownNotice("");
      }
    }, 1000);
    return () => window.clearInterval(id);
  }, [cooldownUntil]);

  function startCooldown() {
    const t = Date.now();
    setNow(t);
    setCooldownUntil(t + RESEND_COOLDOWN_MS);
    // Announced once, politely; the ticking label is not a live region.
    setCooldownNotice("You can send another email in 60 seconds.");
  }

  async function send(target: string): Promise<boolean> {
    if (!target || sendingRef.current) return false;
    const waitMs = cooldownUntil - Date.now();
    if (waitMs > 0) {
      // Say why nothing was sent; the ticking label is not announced.
      const seconds = Math.ceil(waitMs / 1000);
      setCooldownNotice(`You can send another email in ${seconds} second${seconds === 1 ? "" : "s"}.`);
      return false;
    }

    sendingRef.current = true;
    setSending(true);
    setOutcome("idle");
    try {
      const res = await fetch(`${API_BASE}/api/v1/auth/resend-verification`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: target }),
      });
      if (res.ok) {
        setOutcome("sent");
        startCooldown();
        return true;
      }
      if (res.status === 429) {
        setOutcome("rate_limited");
        startCooldown();
      } else {
        setOutcome("error");
      }
      return false;
    } catch {
      setOutcome("error");
      return false;
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }

  async function handleTypedSubmit(e: React.FormEvent) {
    e.preventDefault();
    const target = typedEmail.trim();
    if (!target) {
      setTypedError("Enter the email you signed up with.");
      typedRef.current?.focus();
      return;
    }
    setTypedError(null);
    if (await send(target)) {
      // The new text says what happens now.
      setOutcome("idle");
      moveFocus.current = true;
      setAskedEmail(target);
    }
  }

  function askAgain() {
    setOutcome("idle");
    moveFocus.current = true;
    setAskedEmail(null);
  }

  const resendLabel = coolingDown ? `Resend in ${secondsLeft}s` : "Resend email";

  const shownAddress = <span className="wrap-anywhere font-medium text-ink">{address}</span>;
  const quietLink =
    "inline-flex min-h-11 cursor-pointer items-center justify-center text-sm text-graphite underline underline-offset-2 hover:text-ink md:min-h-8";

  const alerts = (
    <>
      {outcome === "sent" && (
        <InlineAlert tone="info" live className="mb-4 text-left">
          {askedEmail === null
            ? "Sent. It can take a minute to arrive."
            : "Request sent. An email can take a minute to arrive."}
        </InlineAlert>
      )}
      {outcome === "rate_limited" && (
        <InlineAlert tone="danger" className="mb-4 text-left">
          Too many requests. Try again in a minute.
        </InlineAlert>
      )}
      {outcome === "error" && (
        <InlineAlert tone="danger" className="mb-4 text-left">
          The email was not sent. Try again.
        </InlineAlert>
      )}
      <p className="sr-only" role="status" aria-live="polite">
        {cooldownNotice}
      </p>
    </>
  );

  return (
    <div>
      <h1
        ref={headingRef}
        tabIndex={-1}
        className="mb-4 font-display text-3xl font-bold text-ink text-balance outline-none!"
      >
        {address ? "Check your inbox" : "Get a new link"}
      </h1>

      {address ? (
        <>
          <p className="mb-8 text-sm text-graphite text-pretty">
            {askedEmail === null ? (
              <>We sent a link to {shownAddress}. Open it to finish signing up.</>
            ) : (
              <>If {shownAddress} still needs confirming, a new link is on its way. It works for 24 hours.</>
            )}
          </p>
          {alerts}
          <div className="flex flex-col items-stretch gap-3">
            <Button
              type="button"
              variant="secondary"
              fullWidth
              loading={sending}
              loadingLabel="Sending"
              aria-disabled={coolingDown || undefined}
              className={coolingDown ? "cursor-not-allowed opacity-60" : undefined}
              onClick={() => {
                void send(address);
              }}
            >
              {resendLabel}
            </Button>
            {askedEmail === null ? (
              <Link href={withLoginReturn("/register", returnKey)} onClick={() => storeSignupEmail(address)} className={quietLink}>
                Wrong email?
              </Link>
            ) : (
              <button type="button" onClick={askAgain} className={quietLink}>
                Use another email
              </button>
            )}
          </div>
          {askedEmail !== null && <AlreadyConfirmed returnKey={returnKey} />}
        </>
      ) : (
        <>
          <p className="mb-8 text-sm text-graphite text-pretty">
            Enter the email you signed up with to get a new link.
          </p>
          {alerts}
          <form onSubmit={handleTypedSubmit} noValidate className="flex flex-col gap-4 text-left">
            <Field id="resend-email" label="Email" error={typedError}>
              <Input
                ref={typedRef}
                type="email"
                autoComplete="email"
                value={typedEmail}
                onChange={(e) => {
                  setTyped(e.target.value);
                  if (typedError) setTypedError(null);
                }}
              />
            </Field>
            <Button
              type="submit"
              fullWidth
              loading={sending}
              loadingLabel="Sending"
              aria-disabled={coolingDown || undefined}
              className={coolingDown ? "cursor-not-allowed opacity-60" : undefined}
            >
              {coolingDown ? `Send in ${secondsLeft}s` : "Send the link"}
            </Button>
          </form>
          <AlreadyConfirmed returnKey={returnKey} />
        </>
      )}
    </div>
  );
}
