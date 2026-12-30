"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { toastDuration, useUIStore, type Toast } from "@/lib/stores/useUIStore";

// Focus uses the global :focus-visible outline; data-surface on dark toasts
// turns it white.
const CLOSE_BUTTON_CLASSES = [
  "shrink-0 inline-flex items-center justify-center min-h-[44px] min-w-[44px] rounded-none",
  "text-current opacity-80 hover:opacity-100 motion-safe:transition-opacity motion-safe:duration-150",
].join(" ");

const ACTION_CLASSES =
  "shrink-0 inline-flex items-center min-h-[44px] px-2 font-body text-sm font-medium underline underline-offset-2 text-current hover:no-underline";

/**
 * Two persistent live regions: errors in an assertive alert region, every
 * other toast in a polite status region. The regions stay mounted so screen
 * readers announce what is added to them.
 */
export function ToastContainer() {
  const { toasts, removeToast } = useUIStore();
  const errors = toasts.filter((t) => t.type === "error");
  const others = toasts.filter((t) => t.type !== "error");

  return (
    <div
      // A page with a fixed bottom bar sets --toast-bottom so toasts sit above it.
      className="fixed bottom-[var(--toast-bottom,1rem)] right-4 z-[70] flex flex-col gap-2 max-w-sm max-sm:left-4"
    >
      <div role="alert" aria-label="Errors" className="flex flex-col gap-2">
        {errors.map((toast) => (
          <ToastItem key={toast.id} toast={toast} onRemove={removeToast} />
        ))}
      </div>
      <div role="status" aria-live="polite" aria-label="Notifications" className="flex flex-col gap-2">
        {others.map((toast) => (
          <ToastItem key={toast.id} toast={toast} onRemove={removeToast} />
        ))}
      </div>
    </div>
  );
}

interface ToastItemProps {
  toast: Toast;
  onRemove: (id: string) => void;
}

function ToastItem({ toast, onRemove }: ToastItemProps) {
  const { id, message, type, action } = toast;
  // null: the toast stays until dismissed (errors by default).
  const duration = toastDuration(toast);
  const onRemoveRef = useRef(onRemove);
  useEffect(() => {
    onRemoveRef.current = onRemove;
  }, [onRemove]);

  // The countdown pauses while the pointer is over the toast or focus is
  // inside it, and resumes with the time that was left.
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const remainingRef = useRef(duration ?? 0);
  const startedAtRef = useRef(0);
  const hoveredRef = useRef(false);
  const focusedRef = useRef(false);

  function start() {
    if (duration === null || timerRef.current !== null) return;
    startedAtRef.current = Date.now();
    timerRef.current = setTimeout(() => onRemoveRef.current(id), remainingRef.current);
  }

  function pause() {
    if (timerRef.current === null) return;
    clearTimeout(timerRef.current);
    timerRef.current = null;
    remainingRef.current = Math.max(0, remainingRef.current - (Date.now() - startedAtRef.current));
  }

  function sync() {
    if (hoveredRef.current || focusedRef.current) pause();
    else start();
  }

  useEffect(() => {
    remainingRef.current = duration ?? 0;
    start();
    return () => {
      if (timerRef.current !== null) clearTimeout(timerRef.current);
      timerRef.current = null;
    };
    // start reads refs only; the timer is set once per toast.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, duration]);

  return (
    <div
      data-toast-id={id}
      data-toast-type={type}
      data-surface={type === "info" ? "light" : "ink"}
      onMouseEnter={() => {
        hoveredRef.current = true;
        sync();
      }}
      onMouseLeave={() => {
        hoveredRef.current = false;
        sync();
      }}
      onFocus={() => {
        focusedRef.current = true;
        sync();
      }}
      onBlur={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        focusedRef.current = false;
        sync();
      }}
      className={cn(
        "flex items-center gap-3 border pl-4 pr-1 py-1 shadow-brutal text-sm font-body",
        "animate-fade-in-up",
        type === "success" && "bg-success text-white border-success",
        type === "error" && "bg-danger text-white border-danger",
        type === "info" && "bg-paper text-ink border-ink"
      )}
    >
      <span className="min-w-0 flex-1 py-2 [overflow-wrap:anywhere]">{message}</span>
      {action &&
        (action.href?.startsWith("https://") ? (
          <a
            href={action.href}
            target="_blank"
            rel="noopener noreferrer"
            data-toast-action=""
            onClick={action.onClick}
            className={ACTION_CLASSES}
          >
            {action.label}
            <span className="sr-only">, opens in a new tab</span>
          </a>
        ) : action.href !== undefined ? (
          <Link
            href={action.href}
            data-toast-action=""
            onClick={() => {
              onRemoveRef.current(id);
              action.onClick?.();
            }}
            className={ACTION_CLASSES}
          >
            {action.label}
          </Link>
        ) : (
          <button
            type="button"
            data-toast-action=""
            onClick={() => {
              onRemoveRef.current(id);
              action.onClick?.();
            }}
            className={ACTION_CLASSES}
          >
            {action.label}
          </button>
        ))}
      <button
        type="button"
        onClick={() => onRemoveRef.current(id)}
        className={CLOSE_BUTTON_CLASSES}
        aria-label="Dismiss"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </div>
  );
}
