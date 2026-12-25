"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { fetchAPI, APIError } from "@/lib/api";
import { clearAccountData } from "@/lib/auth";
import { CONNECT_APP_KEY, loginReturnPath, withLoginReturn } from "@/lib/loginReturn";
import { clearSignupEmail } from "@/lib/signupEmail";

const GOOGLE_FAILED_MESSAGE = "Signing in with Google did not finish. Try again.";

/** Why this page is open, for a sign-in that leads somewhere. */
function returnNotice(returnKey: string, signedIn: boolean): string {
  if (returnKey === CONNECT_APP_KEY) {
    return `${signedIn ? "Sign in again" : "Log in"} to finish connecting your AI app.`;
  }
  return signedIn ? "Sign in again to create an access token." : "Log in to set up AI agents.";
}

interface LoginFormProps {
  /** True after an account delete (`/login?deleted=1`). */
  deleted?: boolean;
  /** Where to go after signing in (a key from lib/loginReturn); the Dashboard without it. */
  returnKey?: string;
  /** Someone still signed in who has to sign in again; only with a returnKey. */
  signedIn?: boolean;
  /** Google sent the person back without signing in; only with a returnKey. */
  googleFailed?: boolean;
}

export function LoginForm({
  deleted = false,
  returnKey,
  signedIn = false,
  googleFailed = false,
}: LoginFormProps = {}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [formError, setFormError] = useState(googleFailed ? GOOGLE_FAILED_MESSAGE : "");
  const [errorCode, setErrorCode] = useState("");
  const [verificationEmail, setVerificationEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [resendStatus, setResendStatus] = useState<"idle" | "sending" | "sent" | "error">("idle");
  // Shown for this visit only; the query parameter is dropped below.
  const [showDeleted] = useState(deleted);

  useEffect(() => {
    if (!deleted && !googleFailed) return;
    // A bookmarked, shared or reloaded link must not show the notice again.
    window.history.replaceState(window.history.state, "", withLoginReturn("/login", returnKey));
  }, [deleted, googleFailed, returnKey]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError("");
    setErrorCode("");
    setResendStatus("idle");
    setLoading(true);

    try {
      await fetchAPI("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      clearSignupEmail();
      // It may be another account, and this sign-in does not reload the page.
      clearAccountData(queryClient);
      router.refresh();
      router.push(loginReturnPath(returnKey) ?? "/dashboard");
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Something went wrong.";
      const code = err instanceof APIError ? err.code : "";

      if (code === "EMAIL_NOT_VERIFIED") {
        setErrorCode("EMAIL_NOT_VERIFIED");
        setFormError(message);
        setVerificationEmail(email);
      } else {
        setFormError(message || "Invalid email or password.");
      }
    } finally {
      setLoading(false);
    }
  }

  async function handleResendVerification() {
    setResendStatus("sending");
    try {
      await fetchAPI("/auth/resend-verification", {
        method: "POST",
        body: JSON.stringify({ email: verificationEmail }),
      });
      setResendStatus("sent");
    } catch {
      setResendStatus("error");
    }
  }

  function handleGoogleSignIn() {
    window.location.href = withLoginReturn("/api/auth/google/initiate", returnKey);
  }

  return (
    <form onSubmit={handleSubmit} noValidate>
      {showDeleted && (
        <p role="status" className="text-sm text-ink border border-ink bg-paper px-4 py-3 mb-6">
          Your account is deleted.
        </p>
      )}

      {returnKey && (
        <p className="text-sm text-ink border border-ink bg-paper px-4 py-3 mb-6">
          {returnNotice(returnKey, signedIn)}
        </p>
      )}

      <div className="mb-5">
        <label htmlFor="email" className="block text-sm text-ink mb-1">
          Email address
        </label>
        <Input
          id="email"
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
          aria-describedby={formError ? "form-error" : undefined}
        />
      </div>

      <div className="mb-6">
        <div className="flex items-baseline justify-between mb-1">
          <label htmlFor="password" className="block text-sm text-ink">
            Password
          </label>
          <Link
            href={withLoginReturn("/forgot-password", returnKey)}
            className="text-sm text-graphite underline underline-offset-2 hover:no-underline"
          >
            Forgot password?
          </Link>
        </div>
        <Input
          id="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          aria-describedby={formError ? "form-error" : undefined}
        />
      </div>

      {formError && (
        <div id="form-error" role="alert" className="text-sm text-danger mt-2 mb-4">
          <p>{formError}</p>
          {errorCode === "EMAIL_NOT_VERIFIED" && (
            <>
              <button
                type="button"
                onClick={handleResendVerification}
                disabled={resendStatus === "sending" || resendStatus === "sent"}
                className="underline underline-offset-2 hover:no-underline mt-1 text-left disabled:opacity-50"
              >
                {resendStatus === "sending"
                  ? "Sending..."
                  : resendStatus === "sent"
                  ? "Email sent!"
                  : "Resend verification email"}
              </button>
              {resendStatus === "error" && (
                <span className="block text-xs mt-1">Failed to resend. Please try again.</span>
              )}
            </>
          )}
        </div>
      )}

      <Button type="submit" variant="primary" className="w-full mb-4" disabled={loading}>
        {loading ? "Logging in..." : "Log in"}
      </Button>

      <div className="flex items-center gap-3 mb-4">
        <span className="flex-1 h-px bg-border" aria-hidden="true" />
        <span className="text-xs text-graphite">or</span>
        <span className="flex-1 h-px bg-border" aria-hidden="true" />
      </div>

      <Button
        type="button"
        variant="secondary"
        className="w-full mb-6"
        onClick={handleGoogleSignIn}
        aria-label="Sign in with Google"
      >
        Sign in with Google
      </Button>

      {!signedIn && (
        <p className="text-sm text-graphite text-center">
          No account?{" "}
          <Link href={withLoginReturn("/register", returnKey)} className="text-ink underline underline-offset-2 hover:no-underline">
            Create one.
          </Link>
        </p>
      )}
    </form>
  );
}
