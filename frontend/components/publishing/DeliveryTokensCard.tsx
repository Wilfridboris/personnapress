"use client";

import { useId, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { deliveryTokensApi } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { Dialog } from "@/components/ui/Dialog";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { DeliveryTokenCreateResponse, DeliveryTokenScope } from "@/lib/types";

interface Props {
  clientId: string;
}

export function DeliveryTokensCard({ clientId }: Props) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);

  const [showCreateModal, setShowCreateModal] = useState(false);
  const [showRevealModal, setShowRevealModal] = useState(false);
  const [newTokenName, setNewTokenName] = useState("");
  const [newTokenScope, setNewTokenScope] = useState<DeliveryTokenScope>("read");
  const [nameError, setNameError] = useState<string | null>(null);
  const [revealedToken, setRevealedToken] = useState<DeliveryTokenCreateResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<{ id: string; name: string } | null>(null);
  const [showCloseConfirm, setShowCloseConfirm] = useState(false);
  const newTokenBtnRef = useRef<HTMLButtonElement>(null);
  // Set to "New Token" once a revoke succeeds: the revoked row loses its button.
  const revokeReturnRef = useRef<HTMLElement | null>(null);
  // The open revoke target, readable from mutation callbacks.
  const revokeTargetIdRef = useRef<string | null>(null);
  const tokenNameId = useId();

  const { data, isLoading } = useQuery({
    queryKey: ["delivery-tokens", clientId],
    queryFn: () => deliveryTokensApi.list(clientId),
    staleTime: 30_000,
  });

  const createMutation = useMutation({
    mutationFn: ({ name, scope }: { name: string; scope: DeliveryTokenScope }) =>
      deliveryTokensApi.create(clientId, name, scope),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["delivery-tokens", clientId] });
      setShowCreateModal(false);
      setNewTokenName("");
      setNewTokenScope("read");
      setRevealedToken(result);
      setShowRevealModal(true);
      setCopied(false);
    },
    onError: () => {
      addToast("Failed to create token. Please try again.", "error");
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (tokenId: string) => deliveryTokensApi.revoke(clientId, tokenId),
    onSuccess: (_data, tokenId) => {
      queryClient.invalidateQueries({ queryKey: ["delivery-tokens", clientId] });
      // Only close the dialog if it still shows the token that was revoked.
      if (revokeTargetIdRef.current === tokenId) {
        revokeReturnRef.current = newTokenBtnRef.current;
      }
      setRevokeTarget((t) => (t?.id === tokenId ? null : t));
      addToast("Token revoked.", "success");
    },
    onError: () => {
      addToast("Failed to revoke token. Please try again.", "error");
    },
  });

  function handleCreateSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = newTokenName.trim();
    if (!trimmed) {
      setNameError("Token name is required.");
      return;
    }
    setNameError(null);
    createMutation.mutate({ name: trimmed, scope: newTokenScope });
  }

  function handleCopy() {
    if (!revealedToken) return;
    navigator.clipboard.writeText(revealedToken.token).then(() => {
      setCopied(true);
    }).catch(() => {
      addToast("Failed to copy token. Please select and copy it manually.", "error");
    });
  }

  // Every way of closing the reveal dialog (X, Esc, backdrop, Done) comes here.
  function requestRevealClose() {
    if (copied) {
      setShowRevealModal(false);
    } else {
      setShowCloseConfirm(true);
    }
  }

  function openRevoke(target: { id: string; name: string }) {
    revokeReturnRef.current = null;
    revokeTargetIdRef.current = target.id;
    setRevokeTarget(target);
  }

  const tokens = data?.items ?? [];

  return (
    <div className="border border-ink rounded-none p-5">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <KeyRound size={16} className="text-ink" />
          <span className="font-medium text-sm text-ink">Delivery API Tokens</span>
        </div>
        <Button
          ref={newTokenBtnRef}
          variant="secondary"
          onClick={() => {
            setNewTokenName("");
            setNewTokenScope("read");
            setNameError(null);
            setShowCreateModal(true);
          }}
        >
          <Plus size={14} className="mr-1" />
          New Token
        </Button>
      </div>

      <p className="text-xs text-graphite mb-4">
        Use delivery tokens to fetch your published articles from the public API at{" "}
        <code className="bg-paper-deep px-1">/public/v1/articles</code>.
        Tokens are shown once at creation.
      </p>

      {isLoading ? (
        <SkeletonGroup label="delivery tokens" className="space-y-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </SkeletonGroup>
      ) : tokens.length === 0 ? (
        <EmptyState variant="inline" title="No tokens yet." body="Create one to access your public API." />
      ) : (
        <div className="divide-y divide-border">
          {tokens.map((token) => (
            <div key={token.id} className="flex items-center justify-between py-2.5">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-ink font-medium truncate max-w-[180px]">
                    {token.name}
                  </span>
                  <span
                    className="text-[10px] text-graphite border border-ink px-1 py-0 leading-4 uppercase tracking-wide"
                    title={
                      token.scope === "write"
                        ? "Write token: can create articles via the API"
                        : "Read-only token: can fetch published articles only"
                    }
                  >
                    {token.scope === "write" ? "write" : "read"}
                  </span>
                  {token.revoked && (
                    <span className="text-[10px] text-danger border border-danger px-1 py-0 leading-4">
                      revoked
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-graphite mt-0.5">
                  <code>{token.token_prefix}…</code>
                  {token.last_used_at && (
                    <span className="ml-2">
                      last used {new Date(token.last_used_at).toLocaleDateString()}
                    </span>
                  )}
                </div>
              </div>
              {!token.revoked && (
                <button
                  onClick={() => openRevoke({ id: token.id, name: token.name })}
                  className="ml-3 text-graphite hover:text-danger transition-colors"
                  aria-label={`Revoke token ${token.name}`}
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Create token modal */}
      <Dialog
        isOpen={showCreateModal}
        onClose={() => setShowCreateModal(false)}
        title="New delivery token"
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          <div>
            <label htmlFor={tokenNameId} className="block text-sm font-medium text-ink mb-1">
              Token name
            </label>
            <input
              id={tokenNameId}
              type="text"
              value={newTokenName}
              onChange={(e) => {
                setNewTokenName(e.target.value);
                if (nameError) setNameError(null);
              }}
              placeholder="e.g. Production website"
              className="w-full border border-ink rounded-none px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-ink"
              autoFocus
              maxLength={255}
            />
            {nameError && <p className="text-xs text-danger mt-1">{nameError}</p>}
          </div>
          <fieldset>
            <legend className="block text-sm font-medium text-ink mb-2">Scope</legend>
            <div className="space-y-2">
              <label className="flex items-start gap-2 border border-ink rounded-none p-3 cursor-pointer">
                <input
                  type="radio"
                  name="token-scope"
                  value="read"
                  checked={newTokenScope === "read"}
                  onChange={() => setNewTokenScope("read")}
                  className="mt-0.5 accent-ink"
                />
                <span>
                  <span className="block text-sm text-ink font-medium">Read-only</span>
                  <span className="block text-xs text-graphite">
                    Fetch published articles from the public API. Prefix{" "}
                    <code className="bg-paper-deep px-1">ppd_</code>.
                  </span>
                </span>
              </label>
              <label className="flex items-start gap-2 border border-ink rounded-none p-3 cursor-pointer">
                <input
                  type="radio"
                  name="token-scope"
                  value="write"
                  checked={newTokenScope === "write"}
                  onChange={() => setNewTokenScope("write")}
                  className="mt-0.5 accent-ink"
                />
                <span>
                  <span className="block text-sm text-ink font-medium">Write (create articles)</span>
                  <span className="block text-xs text-graphite">
                    Post articles directly to this client as hidden articles. Prefix{" "}
                    <code className="bg-paper-deep px-1">ppw_</code>.
                  </span>
                </span>
              </label>
            </div>
          </fieldset>
          <div data-modal-actions className="flex justify-end gap-2">
            <Button
              variant="secondary"
              type="button"
              onClick={() => setShowCreateModal(false)}
              disabled={createMutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={createMutation.isPending}>
              {createMutation.isPending ? "Creating..." : "Create"}
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Reveal token modal (shown once) */}
      <Dialog
        isOpen={showRevealModal}
        onClose={requestRevealClose}
        title="Token created"
      >
        <div className="space-y-4">
          <p className="text-sm text-graphite">
            Copy this token now. You will not be able to see it again.
          </p>
          <div className="bg-paper-deep border border-border p-3 font-mono text-xs break-all select-all">
            {revealedToken?.token}
          </div>
          <div data-modal-actions className="flex justify-end gap-2">
            <Button variant="secondary" onClick={requestRevealClose}>
              Done
            </Button>
            <Button onClick={handleCopy}>
              {copied ? "Copied" : "Copy token"}
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Closing the reveal dialog before copying. A sibling, never inside the reveal panel. */}
      <ConfirmDialog
        isOpen={showCloseConfirm}
        onClose={() => setShowCloseConfirm(false)}
        onConfirm={() => {
          setShowCloseConfirm(false);
          setShowRevealModal(false);
        }}
        title="Close without copying the token?"
        consequences={["You will not be able to see this token again."]}
        confirmLabel="Close anyway"
        tone="danger"
      />

      {/* Revoke confirmation modal */}
      <ConfirmDialog
        isOpen={revokeTarget !== null}
        onClose={() => {
          revokeTargetIdRef.current = null;
          setRevokeTarget(null);
        }}
        onConfirm={() => revokeTarget && revokeMutation.mutate(revokeTarget.id)}
        title={`Revoke the token ${revokeTarget?.name ?? ""}?`}
        consequences={["Any application using this token loses access immediately."]}
        irreversible
        tone="danger"
        confirmLabel="Revoke token"
        loadingLabel="Revoking"
        isLoading={revokeMutation.isPending}
        triggerRef={revokeReturnRef}
      />
    </div>
  );
}
