"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, useSyncExternalStore } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { CONNECT_APP_KEY, LOGIN_RETURN_PARAM, withLoginReturn } from "@/lib/loginReturn";
import { readSignupEmail, serverSignupEmail, storeSignupEmail, subscribeSignupEmail } from "@/lib/signupEmail";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const MIN_PASSWORD = 8;
const PASSWORD_HINT = "At least 8 characters.";

interface RegisterFormProps {
  /** Where the new account goes after onboarding (a key from lib/loginReturn); the usual place without it. */
  returnKey?: string;
  /** An earlier sign-up left its key in this browser; this one must not use it. */
  staleKey?: boolean;
}

export function RegisterForm({ returnKey, staleKey = false }: RegisterFormProps = {}) {
  const router = useRouter();
  // "Wrong email?" on the inbox page comes back here with the address kept in
  // sessionStorage, so the form starts with it. Typing replaces it.
  const storedEmail = useSyncExternalStore(subscribeSignupEmail, readSignupEmail, serverSignupEmail);
  const [typedEmail, setTypedEmail] = useState<string | null>(null);
  const email = typedEmail ?? storedEmail;
  const [password, setPassword] = useState("");
  const [emailError, setEmailError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  // Two quick submits run before a re-render, so the guard cannot read state.
  const submittingRef = useRef(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (submittingRef.current) return;
    setFormError(null);

    const address = email.trim();
    const nextEmailError = address ? null : "Enter your email address.";
    const nextPasswordError = password.length < MIN_PASSWORD ? PASSWORD_HINT : null;
    setEmailError(nextEmailError);
    setPasswordError(nextPasswordError);
    if (nextEmailError) {
      emailRef.current?.focus();
      return;
    }
    if (nextPasswordError) {
      passwordRef.current?.focus();
      return;
    }

    submittingRef.current = true;
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/v1/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: address, password }),
      });

      if (!res.ok) {
        const data = await res.json().catch(() => null);
        setFormError(data?.detail?.error?.message ?? "The account was not created. Try again.");
        submittingRef.current = false;
        setLoading(false);
        return;
      }

      storeSignupEmail(address);
      // `proxy.ts` keeps the key from this address, or removes an old one when it is empty.
      router.push(staleKey ? `/verify-email?${LOGIN_RETURN_PARAM}=` : withLoginReturn("/verify-email", returnKey));
    } catch {
      setFormError("PersonPress could not be reached. Check your connection and try again.");
      submittingRef.current = false;
      setLoading(false);
    }
  }

  function handleGoogleSignUp() {
    window.location.href = withLoginReturn("/api/auth/google/initiate", returnKey);
  }

  return (
    <form onSubmit={handleSubmit} noValidate>
      {returnKey && (
        <p className="text-sm text-ink border border-ink bg-paper px-4 py-3 mb-6">
          {returnKey === CONNECT_APP_KEY
            ? "Create an account to connect your AI app."
            : "Create an account to set up AI agents."}
        </p>
      )}

      {formError && (
        <InlineAlert tone="danger" className="mb-5">
          {formError}
        </InlineAlert>
      )}

      <Field id="email" label="Email address" error={emailError} className="mb-5">
        <Input
          ref={emailRef}
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => {
            setTypedEmail(e.target.value);
            if (emailError) setEmailError(null);
          }}
        />
      </Field>

      <Field id="password" label="Password" hint={PASSWORD_HINT} error={passwordError} className="mb-6">
        <Input
          ref={passwordRef}
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => {
            setPassword(e.target.value);
            if (passwordError && e.target.value.length >= MIN_PASSWORD) setPasswordError(null);
          }}
        />
      </Field>

      <Button type="submit" variant="primary" fullWidth loading={loading} loadingLabel="Creating account" className="mb-4">
        Create account
      </Button>

      <div className="mb-4 flex items-center gap-3">
        <span className="h-px flex-1 bg-border" aria-hidden="true" />
        <span className="text-xs text-graphite">or</span>
        <span className="h-px flex-1 bg-border" aria-hidden="true" />
      </div>

      <Button type="button" variant="secondary" fullWidth className="mb-6" onClick={handleGoogleSignUp}>
        Sign up with Google
      </Button>

      <p className="mt-4 text-center text-xs text-graphite">
        By registering you agree to our{" "}
        <Link href="/terms" className="underline underline-offset-2">Terms of Service</Link>
        {" "}and{" "}
        <Link href="/privacy" className="underline underline-offset-2">Privacy Policy</Link>.
      </p>

      <p className="text-center text-sm text-graphite">
        Already have an account?{" "}
        <Link href={withLoginReturn("/login", returnKey)} className="text-ink underline underline-offset-2 hover:no-underline">
          Log in.
        </Link>
      </p>
    </form>
  );
}
