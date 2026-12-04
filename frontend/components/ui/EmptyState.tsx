import { createElement, type ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button, type ButtonProps, type ButtonVariant } from "./Button";

export type EmptyStateVariant = "page" | "inline";

export interface EmptyStateProps {
  icon?: LucideIcon;
  /** "No Campaigns yet." Sentence case, ends with a period. */
  title: string;
  /** One sentence: what to do next. */
  body?: string;
  /** One primary action. Its children are the label. */
  action?: ButtonProps;
  secondaryAction?: ButtonProps;
  /** page: dashed box, centred, title as a heading. inline: one graphite line plus a quiet action. */
  variant?: EmptyStateVariant;
  /** Heading level of the title in the page variant; fits the page outline. */
  headingLevel?: 2 | 3;
  /**
   * Page variant only: content under the body in place of the actions, such
   * as the Create choices on an empty list. Left-aligned inside the box. When
   * given, `action` and `secondaryAction` are not rendered, so the box never
   * shows two primaries.
   */
  children?: ReactNode;
  className?: string;
}

// Quiet inline actions keep a 44px target at every breakpoint (size sm drops
// to 32px from md up).
const INLINE_ACTION = "-ml-1 min-h-11 min-w-11 px-1 md:min-h-11";

/**
 * The variant belongs to the EmptyState, not the caller: page actions are one
 * primary and one secondary, inline actions are quiet. Everything else the
 * caller passes (href, onClick, size, icons, className) is applied as given.
 */
function renderAction(props: ButtonProps, variant: ButtonVariant, extraClassName?: string) {
  return (
    <Button
      size={variant === "quiet" ? "sm" : undefined}
      {...props}
      variant={variant}
      className={cn(extraClassName, props.className)}
    />
  );
}

/**
 * Nothing here yet. Page content, not a live region: it is read in order,
 * never announced.
 */
export function EmptyState({
  icon,
  title,
  body,
  action,
  secondaryAction,
  variant = "page",
  headingLevel = 2,
  children,
  className,
}: EmptyStateProps) {
  if (variant === "inline") {
    return (
      <div
        data-empty-state="inline"
        className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-graphite", className)}
      >
        {icon && createElement(icon, { className: "size-4 shrink-0", "aria-hidden": true })}
        <p className="text-pretty">
          {title}
          {body && <> {body}</>}
        </p>
        {action && renderAction(action, "quiet", INLINE_ACTION)}
        {secondaryAction && renderAction(secondaryAction, "quiet", INLINE_ACTION)}
      </div>
    );
  }

  const Heading = headingLevel === 3 ? "h3" : "h2";
  // null, undefined and false render nothing, so they do not count.
  const hasChildren = children != null && children !== false;
  const showActions = !hasChildren && (action || secondaryAction);

  return (
    <div
      data-empty-state="page"
      className={cn(
        "flex flex-col items-center border border-dashed border-border p-12 text-center",
        // Room for cards on a phone.
        hasChildren && "max-md:px-4 max-md:py-8",
        className
      )}
    >
      {icon && createElement(icon, { className: "mb-4 size-8 shrink-0 text-graphite", "aria-hidden": true })}
      <Heading
        className={cn(
          "text-balance text-ink",
          headingLevel === 3
            ? "font-body text-base font-semibold leading-snug"
            : "font-display text-2xl font-bold leading-tight"
        )}
      >
        {title}
      </Heading>
      {body && <p className="mt-2 max-w-md text-sm text-graphite text-pretty">{body}</p>}
      {showActions && (
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          {action && renderAction(action, "primary")}
          {secondaryAction && renderAction(secondaryAction, "secondary")}
        </div>
      )}
      {hasChildren && <div className="mt-6 w-full max-w-lg text-left">{children}</div>}
    </div>
  );
}
