"use client";

import type { ReactNode } from "react";
import { CircleAlert, Info, TriangleAlert } from "lucide-react";
import { Button, type ButtonProps } from "./Button";
import { cn } from "@/lib/utils";

export type InlineAlertTone = "danger" | "info" | "act";

export interface InlineAlertProps {
  /** danger: an error; info: neutral news; act: needs the user's action. */
  tone: InlineAlertTone;
  title?: string;
  /** What happened and how to fix it. */
  children: ReactNode;
  /** One action, e.g. "Retry" or "See plans". Secondary, small by default. */
  action?: ButtonProps;
  /**
   * Announce when it appears. Default true for danger (role="alert"), false
   * otherwise. A live info or act alert uses role="status" (polite).
   */
  live?: boolean;
  className?: string;
}

const toneClasses: Record<InlineAlertTone, string> = {
  danger: "border-danger bg-danger-muted",
  info: "border-ink bg-paper",
  act: "border-ink bg-highlighter",
};

const toneIcon = { danger: CircleAlert, info: Info, act: TriangleAlert } as const;

/** An error or notice that does not belong to one field. */
export function InlineAlert({ tone, title, children, action, live, className }: InlineAlertProps) {
  const isLive = live ?? tone === "danger";
  const role = isLive ? (tone === "danger" ? "alert" : "status") : undefined;
  const Icon = toneIcon[tone];

  return (
    <div role={role} className={cn("flex items-start gap-3 border px-4 py-3", toneClasses[tone], className)}>
      <Icon
        className={cn("mt-0.5 size-4 shrink-0", tone === "danger" ? "text-danger" : "text-ink")}
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        {title && (
          <p className={cn("font-body text-sm font-semibold [overflow-wrap:anywhere]", tone === "danger" ? "text-danger" : "text-ink")}>
            {title}
          </p>
        )}
        <div className="font-body text-sm text-ink text-pretty [overflow-wrap:anywhere]">{children}</div>
        {action && (
          <div className="mt-3">
            <Button variant="secondary" size="sm" {...action} />
          </div>
        )}
      </div>
    </div>
  );
}
