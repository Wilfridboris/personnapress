"use client";

import Link from "next/link";
import {
  cloneElement,
  createElement,
  forwardRef,
  isValidElement,
  useCallback,
  useId,
  useRef,
  type AnchorHTMLAttributes,
  type ButtonHTMLAttributes,
  type MouseEvent,
  type ReactElement,
  type ReactNode,
  type Ref,
} from "react";
import { Loader2, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export type ButtonVariant = "primary" | "secondary" | "danger" | "quiet";
export type ButtonSize = "sm" | "md" | "lg";

type IconElement = ReactElement<{
  className?: string;
  "aria-hidden"?: boolean | "true" | "false";
}>;

/**
 * A Lucide component (`ArrowRight`) from Client Components, or an element
 * (`<ArrowRight />`) from Server Components, whose component functions cannot
 * cross into a Client Component's props.
 */
export type ButtonIcon = LucideIcon | IconElement;

interface ButtonOwnProps {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Shows Loader2 before the label, sets aria-busy, ignores clicks, keeps width and focus. */
  loading?: boolean;
  /** Text shown while loading, e.g. "Approving". Defaults to the label. */
  loadingLabel?: string;
  /** Renders a Next Link with the same styling. */
  href?: string;
  target?: AnchorHTMLAttributes<HTMLAnchorElement>["target"];
  rel?: AnchorHTMLAttributes<HTMLAnchorElement>["rel"];
  iconStart?: ButtonIcon;
  iconEnd?: ButtonIcon;
  /** Why the action is unavailable. Uses aria-disabled so keyboard users can reach it and hear why. */
  disabledReason?: string;
  /** The id of the element that shows the reason, when that is not right under the button. */
  disabledReasonId?: string;
  fullWidth?: boolean;
}

type LabelledButtonProps = { iconOnly?: false };
type IconOnlyButtonProps = { iconOnly: true; "aria-label": string };

export type ButtonProps = ButtonOwnProps &
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, keyof ButtonOwnProps> &
  (LabelledButtonProps | IconOnlyButtonProps);

const variantRest: Record<ButtonVariant, string> = {
  primary: "bg-ink text-white border-ink",
  secondary: "bg-transparent text-ink border-ink",
  danger: "bg-danger text-white border-danger",
  quiet: "bg-transparent text-ink border-transparent underline-offset-4",
};

// Only applied when the button is interactive: inert states get no hover inversion.
// `.shadow-brutal` is unlayered CSS, so removing it on press needs `!`.
const variantInteractive: Record<ButtonVariant, string> = {
  primary:
    "hover:bg-white hover:text-ink active:translate-x-0.5 active:translate-y-0.5 active:shadow-none!",
  secondary: "hover:bg-ink hover:text-white",
  danger: "hover:opacity-85",
  quiet: "hover:underline",
};

// Every size is at least 44px tall below md. `max-md:min-h-[44px]` repeats the
// `min-h-11` floor so the Story 22 mobile touch-target guards keep matching.
const sizeClasses: Record<ButtonSize, string> = {
  sm: "min-h-11 max-md:min-h-[44px] md:min-h-8 px-3 py-1 text-xs",
  md: "min-h-11 max-md:min-h-[44px] md:min-h-10 px-5 py-2.5 text-sm",
  lg: "min-h-12 px-6 py-3 text-base",
};

// Button-only attributes that must not leak onto an anchor.
const BUTTON_ONLY_ATTRS = [
  "type",
  "form",
  "formAction",
  "formEncType",
  "formMethod",
  "formNoValidate",
  "formTarget",
  "name",
  "value",
] as const;

const layerClasses = "col-start-1 row-start-1 inline-flex items-center justify-center gap-2";

function renderIcon(icon: ButtonIcon | undefined, sizeClass: string): ReactNode {
  if (!icon) return null;
  if (isValidElement(icon)) {
    const el = icon as IconElement;
    return cloneElement(el, {
      "aria-hidden": true,
      className: cn("shrink-0", sizeClass, el.props.className),
    });
  }
  return createElement(icon as LucideIcon, {
    "aria-hidden": true,
    className: cn("shrink-0", sizeClass),
  });
}

export const Button = forwardRef<HTMLButtonElement | HTMLAnchorElement, ButtonProps>(
  function Button(props, ref) {
    const {
      variant = "primary",
      size = "md",
      loading = false,
      loadingLabel,
      href,
      target,
      rel,
      iconStart,
      iconEnd,
      iconOnly = false,
      disabledReason,
      disabledReasonId,
      fullWidth = false,
      className,
      children,
      disabled,
      onClick,
      "aria-describedby": callerDescribedBy,
      "aria-disabled": callerAriaDisabled,
      "aria-busy": callerAriaBusy,
      ...rest
    } = props;

    const ownReasonId = useId();
    const reasonId = disabledReasonId ?? ownReasonId;
    const hasReason = typeof disabledReason === "string" && disabledReason.trim().length > 0;

    // Adding or removing the reason wrapper remounts the control. If the old node
    // had focus when it was detached, move focus to the new node so keyboard users
    // are not dropped back to the top of the page.
    const nodeRef = useRef<HTMLButtonElement | HTMLAnchorElement | null>(null);
    const restoreFocusRef = useRef(false);
    const setRefs = useCallback(
      (node: HTMLButtonElement | HTMLAnchorElement | null) => {
        const previous = nodeRef.current;
        if (node) {
          if (restoreFocusRef.current && node !== previous) node.focus();
          restoreFocusRef.current = false;
        } else if (previous && previous.ownerDocument.activeElement === previous) {
          restoreFocusRef.current = true;
        }
        nodeRef.current = node;
        if (typeof ref === "function") ref(node);
        else if (ref) ref.current = node;
      },
      [ref]
    );
    const isLink = href !== undefined;

    // Soft-disabled states stay focusable: aria-disabled instead of the native attribute.
    const softDisabled = loading || hasReason || (isLink && !!disabled);
    const nativeDisabled = !softDisabled && !!disabled;
    const inert = softDisabled || nativeDisabled;
    const dimmed = !loading && (hasReason || !!disabled);

    const iconSize = size === "lg" && !iconOnly ? "size-5" : "size-4";

    const classes = cn(
      "relative inline-flex items-center justify-center gap-2 rounded-none border font-medium",
      "transition-all duration-150",
      iconOnly ? "size-11 p-0 text-sm" : sizeClasses[size],
      variantRest[variant],
      variant === "primary" && !dimmed && "shadow-brutal",
      !inert && variantInteractive[variant],
      // hover:underline does nothing for a lone icon, so give quiet icon buttons a fill.
      !inert && iconOnly && variant === "quiet" && "hover:bg-paper-deep",
      dimmed && "opacity-40 cursor-not-allowed",
      loading && "cursor-wait",
      fullWidth && "w-full",
      className
    );

    const describedBy =
      [callerDescribedBy, hasReason ? reasonId : undefined].filter(Boolean).join(" ") || undefined;

    function handleClick(e: MouseEvent<HTMLButtonElement | HTMLAnchorElement>) {
      if (inert) {
        // A native disabled button never dispatches click, so ancestors never hear it.
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      onClick?.(e as MouseEvent<HTMLButtonElement>);
    }

    const start = renderIcon(iconStart, iconSize);
    const end = renderIcon(iconEnd, iconSize);
    const spinner = <Loader2 className={cn("shrink-0 animate-spin", iconSize)} aria-hidden="true" />;

    let content: ReactNode;
    if (iconOnly) {
      content = loading ? spinner : (start ?? end ?? children);
    } else {
      const showLoadingLayer = loading || loadingLabel !== undefined;
      content = (
        <span className="inline-grid">
          <span className={cn(layerClasses, loading && "invisible")} aria-hidden={loading || undefined}>
            {start}
            {children}
            {end}
          </span>
          {showLoadingLayer && (
            <span className={cn(layerClasses, !loading && "invisible")} aria-hidden={!loading || undefined}>
              {spinner}
              {loadingLabel ?? children}
            </span>
          )}
        </span>
      );
    }

    const shared = {
      className: classes,
      "aria-describedby": describedBy,
      "aria-disabled": softDisabled ? (true as const) : callerAriaDisabled,
      "aria-busy": loading ? (true as const) : callerAriaBusy,
      onClick: handleClick,
    };

    let element: ReactNode;
    if (isLink) {
      const anchorRest: Record<string, unknown> = { ...rest };
      for (const attr of BUTTON_ONLY_ATTRS) delete anchorRest[attr];
      // An inert link keeps its href but must not prefetch or open on middle click.
      const inertLinkProps = inert
        ? {
            prefetch: false,
            onAuxClick: (e: MouseEvent<HTMLAnchorElement>) => e.preventDefault(),
          }
        : {};
      element = (
        <Link
          {...(anchorRest as AnchorHTMLAttributes<HTMLAnchorElement>)}
          {...shared}
          {...inertLinkProps}
          ref={setRefs as Ref<HTMLAnchorElement>}
          href={href}
          target={target}
          rel={rel}
        >
          {content}
        </Link>
      );
    } else {
      element = (
        <button
          {...rest}
          {...shared}
          ref={setRefs as Ref<HTMLButtonElement>}
          disabled={nativeDisabled || undefined}
        >
          {content}
        </button>
      );
    }

    if (!hasReason || disabledReasonId) return element;

    return (
      <span className={cn("inline-flex flex-col items-start gap-1", fullWidth && "flex w-full items-stretch")}>
        {element}
        <span id={reasonId} className="text-xs text-graphite">
          {disabledReason}
        </span>
      </span>
    );
  }
);

Button.displayName = "Button";
