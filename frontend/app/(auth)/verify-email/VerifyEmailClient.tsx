"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const RESEND_COOLDOWN_MS = 60_000;

type ResendStatus = "idle" | "sending" | "sent" | "cooldown" | "rate_limited" | "error";

export function VerifyEmailClient({ email: initialEmail }: { email?: string }) {
  const [email, setEmail] = useState(initialEmail ?? "");
  const [status, setStatus] = useState<ResendStatus>("idle");
  const [lastSent, setLastSent] = useState(0);
  // Two quick clicks run before a re-render, so the guard cannot read state.
  const sendingRef = useRef(false);

  async function handleResend(e?: React.FormEvent) {
    e?.preventDefault();
    const address = email.trim();
    if (!address || sendingRef.current) return;
    const now = Date.now();
    if (now - lastSent < RESEND_COOLDOWN_MS) {
      // Inside the window: say so again; a click after it sends.
      setStatus("cooldown");
      return;
    }

    sendingRef.current = true;
    setStatus("sending");
    try {
      const res = await fetch(`${API_BASE}/api/v1/auth/resend-verification`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: address }),
      });
      if (res.ok) {
        // Only a request the server accepted starts the cooldown.
        setLastSent(now);
        setStatus("sent");
      } else if (res.status === 429) {
        setStatus("rate_limited");
      } else {
        setStatus("error");
      }
    } catch {
      setStatus("error");
    } finally {
      sendingRef.current = false;
    }
  }

  const sending = status === "sending";

  return (
    <div>
      {status === "sent" && (
        <p className="text-sm text-success mb-4" role="status">
          If that address is registered and unverified, a new email is on its way.
        </p>
      )}
      {status === "cooldown" && (
        <p className="text-sm text-graphite mb-4" role="status">
          Please wait a moment before requesting another email.
        </p>
      )}
      {status === "rate_limited" && (
        <p className="text-sm text-danger mb-4" role="alert">
          Too many requests. Wait a minute, then try again.
        </p>
      )}
      {status === "error" && (
        <p className="text-sm text-danger mb-4" role="alert">
          We could not send the email. Try again.
        </p>
      )}
      {initialEmail ? (
        <Button
          type="button"
          variant="secondary"
          onClick={() => handleResend()}
          disabled={sending}
        >
          Resend verification email
        </Button>
      ) : (
        <form onSubmit={handleResend} className="flex flex-col gap-3">
          <label htmlFor="resend-email" className="block text-sm text-ink text-left">
            Email address
          </label>
          <Input
            id="resend-email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <Button
            type="submit"
            variant="secondary"
            disabled={sending || !email.trim()}
          >
            Resend verification email
          </Button>
        </form>
      )}
    </div>
  );
}
