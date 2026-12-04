"use client";

import { useId, useState, type HTMLAttributes, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

interface DisclosureButtonBase {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The id of the panel this button shows and hides. */
  controls: string;
  className?: string;
  id?: string;
}

type LabelledDisclosureButton = DisclosureButtonBase & {
  iconOnly?: false;
  /** Visible text. */
  children: ReactNode;
};

type IconOnlyDisclosureButton = DisclosureButtonBase & {
  /** A 44x44 chevron with no visible text; needs aria-label. */
  iconOnly: true;
  "aria-label": string;
  children?: never;
};

export type DisclosureButtonProps = LabelledDisclosureButton | IconOnlyDisclosureButton;

/**
 * The toggle half of a disclosure, for layouts where the button and the panel
 * are not neighbours. `ChevronDown` turns 180 degrees when open.
 */
export function DisclosureButton(props: DisclosureButtonProps) {
  const { open, onOpenChange, controls, className, id } = props;
  return (
    <button
      type="button"
      id={id}
      aria-expanded={open}
      aria-controls={controls}
      aria-label={props.iconOnly ? props["aria-label"] : undefined}
      onClick={() => onOpenChange(!open)}
      className={cn(
        "inline-flex min-h-11 items-center font-body text-xs text-graphite hover:text-ink",
        "motion-safe:transition-colors motion-safe:duration-150",
        props.iconOnly ? "min-w-11 justify-center" : "gap-1.5 px-2",
        className
      )}
    >
      <ChevronDown
        aria-hidden="true"
        className={cn(
          "size-4 shrink-0 motion-safe:transition-transform motion-safe:duration-150",
          open && "rotate-180"
        )}
      />
      {props.iconOnly ? null : props.children}
    </button>
  );
}

export interface DisclosurePanelProps extends HTMLAttributes<HTMLDivElement> {
  id: string;
  open: boolean;
}

/** The panel half: `hidden` while closed, so it is out of the accessibility tree. */
export function DisclosurePanel({ id, open, children, ...rest }: DisclosurePanelProps) {
  return (
    <div {...rest} id={id} hidden={!open}>
      {children}
    </div>
  );
}

export interface DisclosureProps {
  /**
   * Button text, the same open or closed (e.g. "Tips for better results").
   * aria-expanded and the chevron carry the state, so the name never changes.
   */
  label: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  /** Controlled state; pair with `onOpenChange`. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  className?: string;
  buttonClassName?: string;
  panelClassName?: string;
}

/** A button and the panel it shows and hides, stacked (kit 4.12). */
export function Disclosure({
  label,
  children,
  defaultOpen = false,
  open: controlledOpen,
  onOpenChange,
  className,
  buttonClassName,
  panelClassName,
}: DisclosureProps) {
  const panelId = useId();
  const [uncontrolledOpen, setUncontrolledOpen] = useState(defaultOpen);
  const open = controlledOpen ?? uncontrolledOpen;

  function setOpen(next: boolean) {
    if (controlledOpen === undefined) setUncontrolledOpen(next);
    onOpenChange?.(next);
  }

  return (
    <div className={className}>
      <DisclosureButton open={open} onOpenChange={setOpen} controls={panelId} className={buttonClassName}>
        {label}
      </DisclosureButton>
      <DisclosurePanel id={panelId} open={open} className={panelClassName}>
        {children}
      </DisclosurePanel>
    </div>
  );
}
