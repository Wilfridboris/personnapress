"use client";

import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { DEFAULT_TOAST_DURATION, useUIStore, type Toast } from "@/lib/stores/useUIStore";

const CLOSE_BUTTON_CLASSES = [
  "shrink-0 inline-flex items-center justify-center min-h-[44px] min-w-[44px] rounded-none",
  "text-current opacity-80 hover:opacity-100 transition-opacity motion-reduce:transition-none",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-current",
].join(" ");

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
  const duration = toast.duration ?? DEFAULT_TOAST_DURATION;
  const onRemoveRef = useRef(onRemove);
  useEffect(() => {
    onRemoveRef.current = onRemove;
  }, [onRemove]);

  // The countdown pauses while the pointer is over the toast or focus is
  // inside it, and resumes with the time that was left.
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const remainingRef = useRef(duration);
  const startedAtRef = useRef(0);
  const hoveredRef = useRef(false);
  const focusedRef = useRef(false);

  function start() {
    if (timerRef.current !== null) return;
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
    remainingRef.current = duration;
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
      <span className="flex-1 py-2">{message}</span>
      {action && (
        <button
          type="button"
          data-toast-action=""
          onClick={() => {
            onRemoveRef.current(id);
            action.onClick();
          }}
          className="shrink-0 min-h-[44px] px-2 font-mono text-xs uppercase tracking-[0.08em] underline underline-offset-2 text-current focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-current"
        >
          {action.label}
        </button>
      )}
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
