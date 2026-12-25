"use client";

import { useEffect, useRef, useState, type FormEvent, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AccessLevelChoice } from "@/components/agents/AccessLevelChoice";
import { Button, type ButtonProps } from "@/components/ui/Button";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { AGENT_TOKENS_KEY } from "@/hooks/useAgentTokens";
import { useLeaveGuard } from "@/hooks/useLeaveGuard";
import {
  ACCESS_INSTRUCTIONS,
  ALL_CLIENTS_LINE,
  CREATE_TOKEN_MESSAGES,
  DEFAULT_TOKEN_LIFETIME,
  SIGN_IN_LOSES_FORM,
  TOKEN_NAME_MAX_LENGTH,
  TOKEN_NAME_REQUIRED,
  VERIFY_EMAIL_FAILED,
  VERIFY_EMAIL_SENT,
  createTokenFailure,
  lifetimeLine,
  type CreateTokenFailure,
  type TokenLifetime,
} from "@/lib/aiAgents";
import { APIError, accountApi, agentTokensApi, fetchAPI } from "@/lib/api";
import type { AgentTokenScope } from "@/lib/types";

type LifetimeKey = "30" | "90" | "365" | "none";

const LIFETIMES: Record<LifetimeKey, { label: string; days: TokenLifetime }> = {
  "30": { label: "30 days", days: 30 },
  "90": { label: "90 days", days: 90 },
  "365": { label: "1 year", days: 365 },
  none: { label: "No expiry", days: null },
};
const LIFETIME_OPTIONS = (["30", "90", "365", "none"] as const).map((value) => ({
  value,
  label: LIFETIMES[value].label,
}));
/** How long "Resend email" rests after a send. */
export const RESEND_REST_MS = 30_000;

const DEFAULT_LIFETIME = String(DEFAULT_TOKEN_LIFETIME) as LifetimeKey;

interface CreateTokenDialogProps {
  /** Prefills the name; empty from "New token". */
  initialName: string;
  /** What to know before choosing, read out when the dialog opens. */
  note?: string;
  /** Where "Sign in again" leads. */
  signInHref: string;
  onClose: () => void;
  /** Gets the raw token, the only time it exists in the browser. */
  onCreated: (token: string) => void;
  triggerRef: RefObject<HTMLElement | null>;
}

/** Mounted only while open, so every open starts from Draft only and 90 days. */
export function CreateTokenDialog({
  initialName,
  note,
  signInHref,
  onClose,
  onCreated,
  triggerRef,
}: CreateTokenDialogProps) {
  const queryClient = useQueryClient();
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(initialName);
  const [nameError, setNameError] = useState<string | null>(null);
  const [scope, setScope] = useState<AgentTokenScope>("draft");
  const [lifetime, setLifetime] = useState<LifetimeKey>(DEFAULT_LIFETIME);
  const [creating, setCreating] = useState(false);
  const [failure, setFailure] = useState<CreateTokenFailure | null>(null);
  const [resend, setResend] = useState<"idle" | "sending" | "sent" | "failed" | "rate_limited">("idle");
  const failureRef = useRef<HTMLDivElement>(null);
  // Enter plus a click must create one token only.
  const inFlight = useRef(false);

  // A page that goes away now would lose a token nobody has seen yet.
  useLeaveGuard(creating);

  // The alert is at the top, the submit button can be a screen below it.
  useEffect(() => {
    if (failure) failureRef.current?.scrollIntoView({ block: "nearest" });
  }, [failure]);

  useEffect(() => {
    if (resend !== "sent") return;
    const timer = setTimeout(() => setResend("idle"), RESEND_REST_MS);
    return () => clearTimeout(timer);
  }, [resend]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (inFlight.current) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setNameError(TOKEN_NAME_REQUIRED);
      nameRef.current?.focus();
      return;
    }
    inFlight.current = true;
    setCreating(true);
    setNameError(null);
    setFailure(null);
    setResend("idle");
    try {
      // Not a TanStack mutation: its cache would keep the raw token.
      const created = await agentTokensApi.create({
        name: trimmed,
        scope,
        expires_in_days: LIFETIMES[lifetime].days,
      });
      onCreated(created.token);
    } catch (err) {
      const reason = createTokenFailure(err);
      setFailure(reason);
      if (reason === "no_response" || reason === "limit") {
        void queryClient.invalidateQueries({ queryKey: AGENT_TOKENS_KEY });
      }
    } finally {
      setCreating(false);
      inFlight.current = false;
    }
  }

  async function resendEmail() {
    setResend("sending");
    try {
      const me = await accountApi.getMe();
      await fetchAPI("/auth/resend-verification", {
        method: "POST",
        body: JSON.stringify({ email: me.email }),
      });
      setResend("sent");
    } catch (err) {
      setResend(err instanceof APIError && err.status === 429 ? "rate_limited" : "failed");
    }
  }

  function failureAction(): ButtonProps | undefined {
    if (failure === "sign_in") return { children: "Sign in again", href: signInHref };
    if (failure === "verify_email") {
      return {
        children: "Resend email",
        // Inside the form: the default type would submit it.
        type: "button",
        // The button stays in place once used, so keyboard focus stays too.
        disabledReason: resend === "sent" ? VERIFY_EMAIL_SENT : undefined,
        loadingLabel: "Sending",
        loading: resend === "sending",
        onClick: () => void resendEmail(),
      };
    }
    return undefined;
  }

  return (
    <Dialog
      isOpen
      onClose={onClose}
      title="New access token"
      initialFocusRef={nameRef}
      triggerRef={triggerRef}
      dismissible={!creating}
      descriptionId={note ? "agent-token-note" : undefined}
      className="md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto"
    >
      <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-6 max-md:flex-1">
        {failure && (
          <div ref={failureRef} className="scroll-m-6">
            <InlineAlert tone="danger" action={failureAction()}>
              <p>{CREATE_TOKEN_MESSAGES[failure]}</p>
              {failure === "sign_in" && <p className="mt-1">{SIGN_IN_LOSES_FORM}</p>}
              {resend === "failed" && <p className="mt-1">{VERIFY_EMAIL_FAILED}</p>}
              {resend === "rate_limited" && <p className="mt-1">{CREATE_TOKEN_MESSAGES.rate_limited}</p>}
            </InlineAlert>
          </div>
        )}
        {note && (
          <p id="agent-token-note" className="font-body text-sm text-ink">
            {note}
          </p>
        )}
        <Field id="agent-token-name" label="Name" hint="Name it after the app that will use it." error={nameError}>
          <Input
            ref={nameRef}
            type="text"
            className="max-md:min-h-11"
            autoComplete="off"
            maxLength={TOKEN_NAME_MAX_LENGTH}
            value={name}
            readOnly={creating}
            onChange={(e) => {
              setName(e.target.value);
              setNameError(null);
            }}
          />
        </Field>
        <AccessLevelChoice value={scope} onChange={setScope} disabled={creating} />
        <div>
          <ChoiceGroup
            layout="segmented"
            label="Stops working after"
            instructions={ACCESS_INSTRUCTIONS}
            options={LIFETIME_OPTIONS}
            value={lifetime}
            onChange={setLifetime}
            disabled={creating}
          />
          <p className="mt-2 font-body text-sm text-graphite">{lifetimeLine(LIFETIMES[lifetime].days)}</p>
        </div>
        <p className="font-body text-sm text-ink">{ALL_CLIENTS_LINE}</p>
        <div data-modal-actions className="flex justify-end gap-3">
          <Button type="submit" loading={creating} loadingLabel="Creating">
            Create token
          </Button>
          <Button variant="secondary" onClick={onClose} disabled={creating} type="button">
            Cancel
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
