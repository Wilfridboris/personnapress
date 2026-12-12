"use client";

import { useActionState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { fetchAPI, APIError } from "@/lib/api";
import type { ClientResponse } from "@/lib/types";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { useClientStore } from "@/lib/stores/useClientStore";

type FormState = {
  nameError?: string;
  formError?: string;
  upgradeMessage?: string;
} | null;

const inputClass =
  "w-full bg-transparent border-b border-ink focus:border-b-2 outline-none py-2 text-[0.9375rem] text-ink placeholder:text-graphite";

const labelClass =
  "block text-xs font-sans font-medium text-ink mb-2";

function UpgradePrompt({ message }: { message: string }) {
  return (
    <div role="alert" className="mb-6 border border-border p-4">
      <p className="text-sm text-ink mb-3">{message}</p>
      <Link
        href={CHOOSE_PLAN_HREF}
        className="text-sm border border-ink text-ink px-4 py-2 hover:bg-ink hover:text-white transition-colors rounded-none inline-block focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
      >
        See plans
      </Link>
    </div>
  );
}

/**
 * Where "Skip for now" goes: back to All clients when the user has a Client,
 * else the Dashboard. The label names the place. Until the Client list has
 * loaded, a remembered active Client means All clients; otherwise a neutral
 * "Back" to the Dashboard, so the label never flips from one place to another.
 */
export function skipTarget(
  initialized: boolean,
  clientCount: number,
  hadClient: boolean,
): { href: string; label: string } {
  const hasClient = initialized ? clientCount > 0 : hadClient;
  if (hasClient) return { href: "/clients", label: "Back to All clients" };
  return initialized ? { href: "/dashboard", label: "Back to Dashboard" } : { href: "/dashboard", label: "Back" };
}

export function CreateClientForm() {
  const router = useRouter();
  const clientCount = useClientStore((s) => s.clients.length);
  const initialized = useClientStore((s) => s.isInitialized);
  // Only the active Client id survives a reload (persisted), so it is the early hint.
  const hadClient = useClientStore((s) => s.activeClientId !== null);
  const skip = skipTarget(initialized, clientCount, hadClient);

  async function action(_prev: FormState, formData: FormData): Promise<FormState> {
    const name = (formData.get("name") as string) ?? "";
    const website_url = (formData.get("website_url") as string) ?? "";

    if (!name.trim()) {
      return { nameError: "Client name is required." };
    }

    try {
      const client = await fetchAPI<ClientResponse>("/clients", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          website_url: website_url.trim() || undefined,
        }),
      });
      router.push(`/clients/${client.id}`);
      return null;
    } catch (err) {
      if (err instanceof APIError && err.code === "CLIENT_LIMIT_REACHED") {
        return { upgradeMessage: err.message };
      }
      const message =
        err instanceof APIError ? err.message : "Something went wrong.";
      return { formError: message };
    }
  }

  const [state, dispatch, isPending] = useActionState(action, null);

  return (
    <form action={dispatch} noValidate>
      <PageHeader title="New client" />

      <hr className="border-border my-6" />

      {state?.formError && (
        <p role="alert" className="text-danger text-sm mb-6">
          {state.formError}
        </p>
      )}

      {state?.upgradeMessage && (
        <UpgradePrompt message={state.upgradeMessage} />
      )}

      <div className="space-y-8">
        <div>
          <label htmlFor="name" className={labelClass}>
            Client name
          </label>
          <input
            id="name"
            name="name"
            type="text"
            required
            autoComplete="organization"
            disabled={isPending}
            aria-describedby={state?.nameError ? "name-error" : undefined}
            aria-invalid={!!state?.nameError}
            className={inputClass}
          />
          {state?.nameError && (
            <p id="name-error" className="text-danger text-xs mt-1">
              {state.nameError}
            </p>
          )}
        </div>

        <div>
          <label htmlFor="website_url" className={labelClass}>
            Website URL
          </label>
          <p className="text-sm text-graphite mb-2">
            Recommended: automatic voice setup
          </p>
          <input
            id="website_url"
            name="website_url"
            type="url"
            disabled={isPending}
            className={inputClass}
          />
        </div>
      </div>

      <div className="mt-10 flex items-center gap-6">
        <Button type="submit" loading={isPending} loadingLabel="Creating">
          Create client
        </Button>
        <Link
          href={skip.href}
          className="inline-flex min-h-11 items-center text-sm text-graphite hover:text-ink hover:underline underline-offset-4"
          tabIndex={isPending ? -1 : 0}
        >
          {skip.label}
        </Link>
      </div>
    </form>
  );
}
