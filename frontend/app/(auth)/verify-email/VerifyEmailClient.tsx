"use client";

import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { withLoginReturn } from "@/lib/loginReturn";
import { readSignupEmail, serverSignupEmail, storeSignupEmail, subscribeSignupEmail } from "@/lib/signupEmail";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const RESEND_COOLDOWN_MS = 60_000;

type Outcome = "idle" | "sent" | "rate_limited" | "error";

/**
 * "Check your inbox" after sign-up. The address comes from `?email=` (older
 * links) or from sessionStorage (the sign-up form). Without one, it asks for it.
 */
export function VerifyEmailClient({ email: queryEmail, returnKey }: { email?: string; returnKey?: string }) {
  const storedEmail = useSyncExternalStore(subscribeSignupEmail, readSignupEmail, serverSignupEmail);
  // Set once the typed address is sent, so the page switches to "We sent a link to".
  const [confirmedEmail, setConfirmedEmail] = useState<string | null>(null);
  // An empty or blank `?email=` falls back to the address kept by the sign-up form.
  const address = (confirmedEmail || queryEmail?.trim() || storedEmail).trim();

  const [typedEmail, setTypedEmail] = useState("");
  const [typedError, setTypedError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>("idle");
  const [cooldownUntil, setCooldownUntil] = useState(0);
  const [now, setNow] = useState(0);
  const [cooldownNotice, setCooldownNotice] = useState("");
  // Two quick clicks run before a re-render, so the guard cannot read state.
  const sendingRef = useRef(false);
  const typedRef = useRef<HTMLInputElement>(null);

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
      storeSignupEmail(target);
      setConfirmedEmail(target);
    }
  }

  const resendLabel = coolingDown ? `Resend in ${secondsLeft}s` : "Resend email";

  const alerts = (
    <>
      {outcome === "sent" && (
        <InlineAlert tone="info" live className="mb-4 text-left">
          Sent. It can take a minute to arrive.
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
      <h1 className="mb-4 font-display text-3xl font-bold text-ink">Check your inbox</h1>

      {address ? (
        <>
          <p className="mb-8 text-sm text-graphite text-pretty">
            We sent a link to <span className="break-all font-medium text-ink">{address}</span>. Open it to finish
            signing up.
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
            <Link
              href={withLoginReturn("/register", returnKey)}
              onClick={() => storeSignupEmail(address)}
              className="inline-flex min-h-11 items-center justify-center text-sm text-graphite underline underline-offset-2 hover:text-ink md:min-h-8"
            >
              Wrong email?
            </Link>
          </div>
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
                  setTypedEmail(e.target.value);
                  if (typedError) setTypedError(null);
                }}
              />
            </Field>
            <Button
              type="submit"
              variant="secondary"
              fullWidth
              loading={sending}
              loadingLabel="Sending"
              aria-disabled={coolingDown || undefined}
              className={coolingDown ? "cursor-not-allowed opacity-60" : undefined}
            >
              {coolingDown ? `Send in ${secondsLeft}s` : "Send the link"}
            </Button>
          </form>
        </>
      )}
    </div>
  );
}
