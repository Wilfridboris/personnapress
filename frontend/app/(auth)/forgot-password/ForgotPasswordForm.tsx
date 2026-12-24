"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, MailCheck } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { fetchAPI, APIError } from "@/lib/api";
import { withLoginReturn } from "@/lib/loginReturn";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const EMAIL_REQUIRED = "Enter your email address.";
const EMAIL_INVALID = "Enter a valid email address.";
const SEND_FAILED = "We could not send the link. Try again.";
const RATE_LIMITED = "Too many attempts. Wait a minute and try again.";

/** Seconds "Send again" stays disabled after each send. */
export const RESEND_COOLDOWN_SECONDS = 30;

type SendFailure = { field: string } | { form: string };

function classifyFailure(err: unknown): SendFailure {
  if (err instanceof APIError && err.code === "RATE_LIMIT_EXCEEDED") return { form: RATE_LIMITED };
  if (err instanceof APIError && err.status === 422) return { field: EMAIL_INVALID };
  return { form: SEND_FAILED };
}

interface ReturnKeyProps {
  /** Keeps the way back when this page was opened from signing in again. */
  returnKey?: string;
}

function BackToLogin({ returnKey }: ReturnKeyProps) {
  return (
    <Link
      href={withLoginReturn("/login", returnKey)}
      className="inline-flex items-center gap-1 text-sm text-graphite underline underline-offset-2 hover:no-underline"
    >
      <ArrowLeft className="size-4" aria-hidden="true" />
      Back to log in
    </Link>
  );
}

async function requestReset(email: string): Promise<void> {
  await fetchAPI("/auth/forgot-password", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

export function ForgotPasswordForm({ returnKey }: ReturnKeyProps = {}) {
  const [email, setEmail] = useState("");
  const [emailError, setEmailError] = useState("");
  const [formError, setFormError] = useState("");
  const [loading, setLoading] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [resendStatus, setResendStatus] = useState<"idle" | "sending" | "sent">("idle");
  const [resendError, setResendError] = useState("");
  const [cooldown, setCooldown] = useState(0);

  const inboxHeadingRef = useRef<HTMLHeadingElement>(null);
  const emailInputRef = useRef<HTMLInputElement>(null);
  const focusTarget = useRef<"inbox" | "email" | null>(null);

  useEffect(() => {
    if (cooldown <= 0) return;
    const id = setTimeout(() => setCooldown((s) => s - 1), 1000);
    return () => clearTimeout(id);
  }, [cooldown]);

  useEffect(() => {
    const target = focusTarget.current;
    focusTarget.current = null;
    if (target === "inbox") inboxHeadingRef.current?.focus();
    if (target === "email") emailInputRef.current?.focus();
  }, [sentTo]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError("");
    const value = email.trim();
    if (!value) {
      setEmailError(EMAIL_REQUIRED);
      return;
    }
    if (!EMAIL_PATTERN.test(value)) {
      setEmailError(EMAIL_INVALID);
      return;
    }
    setEmailError("");
    setLoading(true);
    try {
      await requestReset(value);
      focusTarget.current = "inbox";
      setSentTo(value);
      setResendStatus("idle");
      setResendError("");
      setCooldown(RESEND_COOLDOWN_SECONDS);
    } catch (err: unknown) {
      const failure = classifyFailure(err);
      if ("field" in failure) setEmailError(failure.field);
      else setFormError(failure.form);
    } finally {
      setLoading(false);
    }
  }

  async function handleSendAgain() {
    if (!sentTo || cooldown > 0) return;
    setResendError("");
    setResendStatus("sending");
    try {
      await requestReset(sentTo);
      setResendStatus("sent");
      setCooldown(RESEND_COOLDOWN_SECONDS);
    } catch (err: unknown) {
      setResendStatus("idle");
      const failure = classifyFailure(err);
      setResendError("form" in failure ? failure.form : SEND_FAILED);
    }
  }

  function handleUseDifferentEmail() {
    focusTarget.current = "email";
    setSentTo(null);
    setEmail("");
    setResendStatus("idle");
    setResendError("");
    setCooldown(0);
  }

  if (sentTo) {
    const sendAgainLabel =
      resendStatus === "sending"
        ? "Sending..."
        : cooldown > 0
          ? `Send again in ${cooldown}s`
          : "Send again";
    return (
      <div className="border border-border bg-paper p-6">
        <MailCheck className="size-6 text-ink mb-4" aria-hidden="true" />
        <h1
          ref={inboxHeadingRef}
          tabIndex={-1}
          className="font-display text-2xl font-bold text-ink mb-4 focus:outline-none"
        >
          Check your inbox
        </h1>
        <p role="status" className="text-sm text-ink mb-3">
          If an account uses <span className="font-medium break-all">{sentTo}</span>, a reset link
          is on its way. It expires in 60 minutes.
        </p>
        <p className="text-sm text-graphite mb-6">
          No email after a few minutes? Check your spam folder or send it again.
        </p>

        <Button
          type="button"
          variant="secondary"
          className="w-full mb-3"
          onClick={handleSendAgain}
          disabled={resendStatus === "sending" || cooldown > 0}
        >
          {sendAgainLabel}
        </Button>
        {resendStatus === "sent" && (
          <p role="status" className="text-sm text-success mb-3">
            Sent again.
          </p>
        )}
        {resendError && (
          <p role="alert" className="text-sm text-danger mb-3">
            {resendError}
          </p>
        )}

        <div className="flex items-center justify-between gap-4 mt-2">
          <button
            type="button"
            onClick={handleUseDifferentEmail}
            className="text-sm text-graphite underline underline-offset-2 hover:no-underline"
          >
            Use a different email
          </button>
          <BackToLogin returnKey={returnKey} />
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit} noValidate>
      <h1 className="font-display text-3xl font-bold text-ink mb-4">Reset your password</h1>
      <p className="text-sm text-graphite mb-8">
        Enter the email you use for PersonPress. We will send you a link to choose a new password.
      </p>

      <div className="mb-6">
        <label htmlFor="email" className="block text-sm text-ink mb-1">
          Email address
        </label>
        <Input
          ref={emailInputRef}
          id="email"
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => {
            setEmail(e.target.value);
            if (emailError) setEmailError("");
          }}
          required
          aria-invalid={emailError ? true : undefined}
          aria-describedby={emailError ? "email-error" : formError ? "form-error" : undefined}
        />
        {emailError && (
          <p id="email-error" role="alert" className="text-xs text-danger mt-1">
            {emailError}
          </p>
        )}
      </div>

      {formError && (
        <p id="form-error" role="alert" className="text-sm text-danger mb-4">
          {formError}
        </p>
      )}

      <Button type="submit" variant="primary" className="w-full mb-6" disabled={loading}>
        {loading ? "Sending..." : "Send reset link"}
      </Button>

      <BackToLogin returnKey={returnKey} />
    </form>
  );
}
