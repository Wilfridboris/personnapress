"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, CircleCheck } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { fetchAPI, APIError } from "@/lib/api";

const ALLOWED_REDIRECT_PATHS = new Set(["/dashboard", "/onboarding"]);

function safeRedirectPath(path: string | undefined | null): string {
  if (path && ALLOWED_REDIRECT_PATHS.has(path)) return path;
  return "/dashboard";
}

const MIN_CHARS = 8;
// bcrypt only reads the first 72 bytes; the server refuses anything longer.
const MAX_BYTES = 72;
const TOO_SHORT = "Use at least 8 characters.";
const TOO_LONG = "Use a shorter password.";
const MISMATCH = "The passwords do not match.";
const LINK_DEAD = "This reset link no longer works. Request a new one.";
const RATE_LIMITED = "Too many attempts. Wait a minute and try again.";
const SAVE_FAILED = "We could not save your password. Try again.";

/** Length in characters as a person counts them (code points, not UTF-16 units). */
function charCount(value: string): number {
  return [...value].length;
}

function byteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

function passwordProblem(value: string): string {
  if (charCount(value) < MIN_CHARS) return TOO_SHORT;
  if (byteLength(value) > MAX_BYTES) return TOO_LONG;
  return "";
}

type ValidationIssue = { loc?: unknown[]; type?: string };

/** Map a FastAPI 422 to what the person can act on. */
function classify422(err: APIError): "token" | "short" | "long" | null {
  const issues = (err.detail?.errors as ValidationIssue[] | undefined) ?? [];
  for (const issue of issues) {
    const loc = Array.isArray(issue.loc) ? issue.loc : [];
    if (loc.includes("token")) return "token";
  }
  for (const issue of issues) {
    const loc = Array.isArray(issue.loc) ? issue.loc : [];
    if (loc.includes("password")) return issue.type === "string_too_short" ? "short" : "long";
  }
  return null;
}

type View =
  | { kind: "form" }
  | { kind: "invalid"; message: string }
  | { kind: "success"; redirect: string };

function BackToLogin() {
  return (
    <Link
      href="/login"
      className="inline-flex items-center gap-1 text-sm text-graphite underline underline-offset-2 hover:no-underline"
    >
      <ArrowLeft className="size-4" aria-hidden="true" />
      Back to log in
    </Link>
  );
}

export function ResetPasswordClient() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const urlToken = searchParams.get("token");
  // Read once, then keep it only in memory: the token leaves the address bar.
  const [token] = useState(() => urlToken ?? "");

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [confirmError, setConfirmError] = useState("");
  const [formError, setFormError] = useState("");
  const [loading, setLoading] = useState(false);
  const [view, setView] = useState<View>(
    token ? { kind: "form" } : { kind: "invalid", message: LINK_DEAD },
  );
  const headingRef = useRef<HTMLHeadingElement>(null);
  const moveFocus = useRef(false);

  useEffect(() => {
    if (urlToken) router.replace("/reset-password");
  }, [urlToken, router]);

  useEffect(() => {
    if (moveFocus.current) {
      moveFocus.current = false;
      headingRef.current?.focus();
    }
  }, [view]);

  function switchView(next: View) {
    moveFocus.current = true;
    setView(next);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError("");

    const pwError = passwordProblem(password);
    const cfError = !pwError && confirm !== password ? MISMATCH : "";
    setPasswordError(pwError);
    setConfirmError(cfError);
    if (pwError || cfError) return;

    setLoading(true);
    try {
      const data = await fetchAPI<{ redirect_url?: string }>("/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({ token, password }),
      });
      switchView({ kind: "success", redirect: safeRedirectPath(data?.redirect_url) });
    } catch (err: unknown) {
      const apiErr = err instanceof APIError ? err : null;
      const code = apiErr?.code ?? "";
      if (code === "TOKEN_EXPIRED" || code === "TOKEN_INVALID") {
        switchView({ kind: "invalid", message: apiErr?.message || LINK_DEAD });
      } else if (code === "RATE_LIMIT_EXCEEDED") {
        setFormError(RATE_LIMITED);
      } else if (apiErr?.status === 422) {
        const kind = classify422(apiErr);
        if (kind === "token") switchView({ kind: "invalid", message: LINK_DEAD });
        else if (kind === "short") setPasswordError(TOO_SHORT);
        else if (kind === "long") setPasswordError(TOO_LONG);
        else setFormError(SAVE_FAILED);
      } else {
        setFormError(SAVE_FAILED);
      }
    } finally {
      setLoading(false);
    }
  }

  function handleContinue(redirect: string) {
    router.refresh();
    router.replace(redirect);
  }

  if (view.kind === "invalid") {
    return (
      <div>
        <h1
          ref={headingRef}
          tabIndex={-1}
          className="font-display text-2xl font-bold text-ink mb-4 focus:outline-none"
        >
          This link no longer works
        </h1>
        <p role="status" className="text-sm text-ink mb-6">
          {view.message}
        </p>
        <Link
          href="/forgot-password"
          className="inline-flex w-full items-center justify-center rounded-none px-[1.25rem] py-[0.625rem] max-md:min-h-[44px] text-sm font-medium bg-ink text-white border border-transparent shadow-[4px_4px_0px_#111111] hover:bg-white hover:text-ink hover:border-ink hover:shadow-none transition-all duration-150 mb-6"
        >
          Request a new link
        </Link>
        <BackToLogin />
      </div>
    );
  }

  if (view.kind === "success") {
    return (
      <div>
        <CircleCheck className="size-6 text-success mb-4" aria-hidden="true" />
        <h1
          ref={headingRef}
          tabIndex={-1}
          className="font-display text-2xl font-bold text-ink mb-2 focus:outline-none"
        >
          Your password is updated
        </h1>
        <p role="status" className="text-sm text-graphite mb-6">
          You are signed in.
        </p>
        <Button
          type="button"
          variant="primary"
          className="w-full"
          onClick={() => handleContinue(view.redirect)}
        >
          Continue
        </Button>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit} noValidate>
      <h1 className="font-display text-3xl font-bold text-ink mb-8">Choose a new password</h1>

      <div className="mb-5">
        <label htmlFor="new-password" className="block text-sm text-ink mb-1">
          New password
        </label>
        <Input
          id="new-password"
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => {
            setPassword(e.target.value);
            if (passwordError) setPasswordError("");
          }}
          required
          aria-invalid={passwordError ? true : undefined}
          aria-describedby={passwordError ? "new-password-error" : "new-password-hint"}
        />
        {passwordError ? (
          <p id="new-password-error" role="alert" className="text-xs text-danger mt-1">
            {passwordError}
          </p>
        ) : (
          <p id="new-password-hint" className="text-xs text-graphite mt-1">
            At least 8 characters
          </p>
        )}
      </div>

      <div className="mb-6">
        <label htmlFor="confirm-password" className="block text-sm text-ink mb-1">
          Confirm new password
        </label>
        <Input
          id="confirm-password"
          type="password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => {
            setConfirm(e.target.value);
            if (confirmError) setConfirmError("");
          }}
          required
          aria-invalid={confirmError ? true : undefined}
          aria-describedby={confirmError ? "confirm-password-error" : undefined}
        />
        {confirmError && (
          <p id="confirm-password-error" role="alert" className="text-xs text-danger mt-1">
            {confirmError}
          </p>
        )}
      </div>

      {formError && (
        <p id="form-error" role="alert" className="text-sm text-danger mb-4">
          {formError}
        </p>
      )}

      <Button type="submit" variant="primary" className="w-full mb-6" disabled={loading}>
        {loading ? "Saving..." : "Save new password"}
      </Button>

      <BackToLogin />
    </form>
  );
}
