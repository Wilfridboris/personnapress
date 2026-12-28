"use client";

import { decodeJwt } from "jose";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent, type MouseEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { fetchAPI, APIError } from "@/lib/api";
import { withLoginReturn } from "@/lib/loginReturn";
import { MISMATCH, TOO_LONG, TOO_SHORT, classify422, passwordProblem } from "@/lib/passwordRules";
import { NEW_LINK_HREF, clearSignupEmail, storeSignupEmail } from "@/lib/signupEmail";
import { AlreadyConfirmed } from "../AlreadyConfirmed";

const ALLOWED_REDIRECT_PATHS = new Set(["/onboarding", "/dashboard"]);

function safeRedirectPath(path: string | undefined | null): string {
  if (path && ALLOWED_REDIRECT_PATHS.has(path)) return path;
  return "/onboarding";
}

/** The address the link names, only to show it: the server alone decides what the link is worth. */
function addressIn(token: string): string {
  try {
    const { sub } = decodeJwt(token);
    return sub && sub.length <= 254 && /^[^\s@]+@[^\s@]+$/.test(sub) ? sub : "";
  } catch {
    return "";
  }
}

const LINK_MISSING = "This page needs the full link from the email. If you cannot find the email, request a new one.";
const LINK_EXPIRED = "Links work for 24 hours. Request a new one.";
const LINK_DEAD = "Request a new one, then open the latest email.";
const PASSWORD_MISSING = "Enter the password you chose.";
const PASSWORD_WRONG = "This is not the password chosen at sign-up. Try again, or set a new one.";
const RATE_LIMITED = "Too many attempts. Wait a minute and try again.";
const UNREACHABLE = "PersonPress could not be reached. Check your connection and try again.";
const FAILED = "Your email was not confirmed. Try again.";

type View =
  | { kind: "confirm" }
  /** This browser did not sign up, so the link alone is not enough. */
  | { kind: "password" }
  /** `from`: where the way back leads. */
  | { kind: "newPassword"; from: "confirm" | "password" }
  | { kind: "already" }
  | { kind: "dead"; title: string; message: string };

const DEAD_TITLE = "This link no longer works";

type Answer = { redirect_url?: string; status?: string };
type Errors = { password?: string; confirm?: string; form?: string };

/**
 * The page the link in the verification email opens. Opening it changes
 * nothing: mail scanners open links too. Only a button sends the token.
 */
export function VerifyEmailConfirmClient({ returnKey }: { returnKey?: string }) {
  const router = useRouter();
  const urlToken = useSearchParams().get("token");
  // Read once, then keep it only in memory: the token leaves the address bar.
  const [token] = useState(() => urlToken ?? "");

  const [view, setView] = useState<View>(
    token
      ? { kind: "confirm" }
      : { kind: "dead", title: "Open the link in your email again", message: LINK_MISSING },
  );
  const [email, setEmail] = useState(() => addressIn(token));
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [sending, setSending] = useState(false);
  // Two quick clicks run before a re-render, so the guard cannot read state.
  const inFlight = useRef(false);
  // A new password was sent and no answer came back, so it may have been saved.
  const [newPasswordUnsure, setNewPasswordUnsure] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);
  const moveFocus = useRef(false);

  useEffect(() => {
    // null, never history.state: Next skips a state that is its own, and then
    // its router would still hold the address with the token.
    if (urlToken) window.history.replaceState(null, "", "/verify-email/confirm");
  }, [urlToken]);

  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    headingRef.current?.focus();
  }, [view]);

  function switchView(next: View) {
    moveFocus.current = true;
    setPassword("");
    setConfirm("");
    setErrors({});
    setView(next);
  }

  /** The second click of a double click lands on whatever the first one put there, so it does nothing. */
  function switchOnClick(e: MouseEvent, next: View) {
    if (e.detail < 2) switchView(next);
  }

  function refusePassword(message: string) {
    setErrors({ password: message });
    passwordRef.current?.focus();
  }

  async function send(extra: { password?: string; new_password?: string } = {}) {
    if (inFlight.current) return;
    inFlight.current = true;
    setErrors({});
    setSending(true);
    try {
      const answer = await fetchAPI<Answer>("/auth/verify-email", {
        method: "POST",
        body: JSON.stringify({ token, ...extra }),
      });
      clearSignupEmail();
      if (answer?.status === "already_verified") {
        switchView({ kind: "already" });
      } else {
        // The button stays busy until the next page is there.
        router.replace(safeRedirectPath(answer?.redirect_url));
        return;
      }
    } catch (err: unknown) {
      refuse(err, extra);
    }
    inFlight.current = false;
    setSending(false);
  }

  function refuse(err: unknown, sent: { password?: string; new_password?: string }) {
    // Status 0: something in between answered, not the API.
    const answered = err instanceof APIError && err.status >= 400 && err.status < 500;
    if (sent.new_password && !answered) setNewPasswordUnsure(true);
    if (!(err instanceof APIError)) {
      setErrors({ form: UNREACHABLE });
      return;
    }
    const invalid = err.status === 422 ? classify422(err, sent.new_password ? "new_password" : "password") : null;
    if (err.code === "PASSWORD_REQUIRED") {
      const address = err.detail?.email;
      if (typeof address === "string") setEmail(address);
      switchView({ kind: "password" });
    } else if (err.code === "TOKEN_EXPIRED") {
      switchView({ kind: "dead", title: DEAD_TITLE, message: LINK_EXPIRED });
    } else if (err.code === "TOKEN_INVALID" || invalid === "token") {
      switchView({ kind: "dead", title: DEAD_TITLE, message: LINK_DEAD });
    } else if (err.code === "INVALID_CREDENTIALS" || (invalid && sent.password)) {
      refusePassword(PASSWORD_WRONG);
    } else if (invalid) {
      refusePassword(invalid === "short" ? TOO_SHORT : TOO_LONG);
    } else {
      setErrors({ form: err.code === "RATE_LIMIT_EXCEEDED" ? RATE_LIMITED : FAILED });
    }
  }

  function submitPassword(e: FormEvent) {
    e.preventDefault();
    if (!password) refusePassword(PASSWORD_MISSING);
    else void send({ password });
  }

  function submitNewPassword(e: FormEvent) {
    e.preventDefault();
    const problem = passwordProblem(password);
    if (problem) {
      refusePassword(problem);
    } else if (confirm !== password) {
      setErrors({ confirm: MISMATCH });
      confirmRef.current?.focus();
    } else {
      void send({ new_password: password });
    }
  }

  function heading(title: string, text: ReactNode) {
    return (
      <>
        <h1
          ref={headingRef}
          tabIndex={-1}
          className="mb-4 font-display text-3xl font-bold text-ink text-balance outline-none!"
        >
          {title}
        </h1>
        <p className="mb-8 text-sm text-graphite text-pretty">{text}</p>
      </>
    );
  }

  const address = email ? <span className="wrap-anywhere font-medium text-ink">{email}</span> : "this account";
  const alert = errors.form && (
    <InlineAlert tone="danger" className="mb-5">
      {errors.form}
    </InlineAlert>
  );
  // Tells a password manager whose password this is.
  const username = <input type="email" autoComplete="username" value={email} readOnly hidden />;

  if (view.kind === "dead") {
    return (
      <div>
        {heading(view.title, view.message)}
        {/* The next page starts with the address, when the link named one. */}
        <Button href={NEW_LINK_HREF} fullWidth onClick={() => email && storeSignupEmail(email)}>
          Request a new link
        </Button>
        <AlreadyConfirmed returnKey={returnKey} />
      </div>
    );
  }

  if (view.kind === "already") {
    return (
      <div>
        {newPasswordUnsure
          ? heading("Your email is confirmed", "Log in with the new password you set, or reset it.")
          : heading("Your email is already confirmed", "You can log in with your email and password.")}
        <Button href={withLoginReturn("/login", returnKey)} fullWidth>
          Log in
        </Button>
        <p className="mt-6 text-sm">
          <Link
            href={withLoginReturn("/forgot-password", returnKey)}
            className="text-graphite underline underline-offset-2 hover:no-underline"
          >
            Forgot password?
          </Link>
        </p>
      </div>
    );
  }

  if (view.kind === "password") {
    return (
      <div>
        {heading(
          "Enter the password you chose",
          <>
            We could not tell that you signed up in this browser. Enter the password for {address} to confirm your
            email.
          </>,
        )}
        <form onSubmit={submitPassword} noValidate>
          {alert}
          {username}
          <Field id="password" label="Password" error={errors.password} className="mb-6">
            <Input
              ref={passwordRef}
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (errors.password) setErrors({});
              }}
            />
          </Field>
          <Button type="submit" fullWidth loading={sending} loadingLabel="Confirming">
            Confirm your email
          </Button>
        </form>
        <div className="mt-8 border-t border-border pt-6">
          <p className="mb-3 text-sm text-graphite text-pretty">
            Forgot it, or did someone else sign up with your address?
          </p>
          <Button
            type="button"
            variant="secondary"
            fullWidth
            disabled={sending}
            onClick={(e) => switchOnClick(e, { kind: "newPassword", from: "password" })}
          >
            Set a new password instead
          </Button>
        </div>
      </div>
    );
  }

  if (view.kind === "newPassword") {
    return (
      <div>
        {heading(
          "Set a new password",
          <>This replaces the password chosen at sign-up for {address}.</>,
        )}
        <form onSubmit={submitNewPassword} noValidate>
          {alert}
          {username}
          <Field
            id="new-password"
            label="New password"
            hint="At least 8 characters."
            error={errors.password}
            className="mb-5"
          >
            <Input
              ref={passwordRef}
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (errors.password || errors.confirm) setErrors({});
              }}
            />
          </Field>
          <Field id="confirm-password" label="Confirm new password" error={errors.confirm} className="mb-6">
            <Input
              ref={confirmRef}
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => {
                setConfirm(e.target.value);
                if (errors.confirm) setErrors({});
              }}
            />
          </Field>
          <Button type="submit" fullWidth loading={sending} loadingLabel="Saving" className="mb-3">
            Save and confirm your email
          </Button>
        </form>
        <Button
          type="button"
          variant="quiet"
          fullWidth
          disabled={sending}
          onClick={(e) => switchOnClick(e, { kind: view.from })}
        >
          Use your sign-up password
        </Button>
      </div>
    );
  }

  return (
    <div>
      {heading("Finish signing up", <>Confirm that {email ? address : "this email address"} is yours.</>)}
      {alert}
      {/* Not a form: sent before the page is ready, a form would reload the page without the token. */}
      <Button type="button" fullWidth loading={sending} loadingLabel="Confirming" onClick={() => void send()}>
        Confirm your email
      </Button>
      <div className="mt-8 border-t border-border pt-6">
        <p className="mb-3 text-sm text-graphite text-pretty">
          If you did not sign up for PersonPress, close this page. If someone else signed up for you in this browser,
          choose your own password.
        </p>
        <Button
          type="button"
          variant="secondary"
          fullWidth
          disabled={sending}
          onClick={(e) => switchOnClick(e, { kind: "newPassword", from: "confirm" })}
        >
          Set a new password instead
        </Button>
      </div>
    </div>
  );
}
