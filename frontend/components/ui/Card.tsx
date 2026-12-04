import { createElement, type HTMLAttributes, type MouseEvent, type ReactNode } from "react";
import Link from "next/link";
import { cn } from "@/lib/utils";

export type CardElement = "div" | "article" | "section" | "li";
export type CardTone = "default" | "active" | "sunken" | "moving" | "problem";
export type CardPadding = "sm" | "md" | "lg";

export interface CardProps extends HTMLAttributes<HTMLElement> {
  /** Lists of cards are real lists: use "li" inside a ul. */
  as?: CardElement;
  /** sunken: paper-deep, no shadow. moving: dashed ink border. problem: danger border. */
  tone?: CardTone;
  /**
   * The whole card opens through one link: put a CardLink on the title.
   * Hover and focus within show the hard shadow; keyboard focus on the
   * CardLink also draws the focus outline around the whole card. Other
   * controls inside sit above the stretched link with `relative z-10`.
   * A sunken card stays flat (kit 4.6: sunken has no shadow) and shows only
   * the focus outline.
   */
  interactive?: boolean;
  /** 12 / 16 / 24px. */
  padding?: CardPadding;
}

const toneClasses: Record<CardTone, string> = {
  default: "bg-white border border-border",
  active: "bg-highlighter border border-ink shadow-brutal",
  sunken: "bg-paper-deep border border-border",
  moving: "bg-white border border-dashed border-ink",
  problem: "bg-white border border-danger",
};

const paddingClasses: Record<CardPadding, string> = {
  sm: "p-3",
  md: "p-4",
  lg: "p-6",
};

// Arbitrary shadow, not `.shadow-brutal`: that class is unlayered CSS and
// cannot take hover or focus-within variants.
const interactiveShadow =
  "transition-shadow duration-150 hover:shadow-[4px_4px_0px_0px_var(--color-ink)] focus-within:shadow-[4px_4px_0px_0px_var(--color-ink)]";

// The global focus outline, moved from the CardLink to the card it stands for.
const cardLinkFocusOutline =
  "has-[[data-card-link]:focus-visible]:outline-2 has-[[data-card-link]:focus-visible]:outline-offset-2 has-[[data-card-link]:focus-visible]:outline-ink";

export function Card({
  as = "div",
  tone = "default",
  interactive = false,
  padding = "md",
  className,
  children,
  ...props
}: CardProps) {
  return createElement(
    as,
    {
      ...props,
      className: cn(
        // Always positioned: a CardLink's stretched box stays inside its card.
        "relative rounded-none",
        toneClasses[tone],
        paddingClasses[padding],
        // Any card holding a CardLink shows that link's keyboard focus.
        cardLinkFocusOutline,
        interactive && tone !== "sunken" && interactiveShadow,
        className
      ),
    },
    children
  );
}

export interface CardLinkProps {
  href: string;
  children: ReactNode;
  className?: string;
  /** Ids of the text that describes the card (its description, a reason). */
  "aria-describedby"?: string;
  /**
   * The choice is unavailable. The link keeps its role and stays focusable
   * (aria-disabled) so its reason is heard, but has no href and goes nowhere.
   */
  disabled?: boolean;
  /** Runs when the link is followed, e.g. to close the dialog it sits in. */
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void;
}

const cardLinkClasses =
  // The card draws the focus outline (see Card), so the link drops its own.
  // `!` because the global :focus-visible rule is unlayered.
  "text-ink after:absolute after:inset-0 after:content-[''] focus-visible:outline-none!";

/**
 * The one link of an interactive Card, on its title. Its box is stretched
 * over the whole card, so the card has one accessible name: the title.
 */
export function CardLink({
  href,
  children,
  className,
  "aria-describedby": describedBy,
  disabled = false,
  onClick,
}: CardLinkProps) {
  if (disabled) {
    return (
      <a
        role="link"
        aria-disabled="true"
        tabIndex={0}
        aria-describedby={describedBy}
        data-card-link=""
        className={cn(cardLinkClasses, "cursor-not-allowed", className)}
      >
        {children}
      </a>
    );
  }

  return (
    <Link
      href={href}
      data-card-link=""
      aria-describedby={describedBy}
      onClick={onClick}
      className={cn(cardLinkClasses, "hover:underline hover:underline-offset-4", className)}
    >
      {children}
    </Link>
  );
}
