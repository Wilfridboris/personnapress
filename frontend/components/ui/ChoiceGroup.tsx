"use client";

import {
  isValidElement,
  useId,
  useRef,
  useState,
  type ComponentType,
  type KeyboardEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import { Check } from "lucide-react";
import { Tooltip } from "./Tooltip";
import { cn } from "@/lib/utils";

/**
 * A decorative mark: a component taking className (a lucide icon) or a ready
 * element (e.g. a PlatformIcon). Always hidden from assistive technology.
 */
export type ChoiceIcon = ComponentType<{ className?: string }> | ReactElement;

export interface ChoiceOption<T extends string> {
  value: T;
  label: string;
  /** One line under the label, read as the option's description. */
  hint?: string;
  /** Decorative; the label carries the name. */
  icon?: ChoiceIcon;
  /** A short tag after the label, e.g. "New". Read as part of the description. */
  badge?: string;
  /**
   * Why this option cannot be chosen. The option stays reachable with the arrow
   * keys, is drawn at 40% opacity and shows the reason in text under it.
   */
  disabledReason?: string;
  /** Extra detail shown on hover and focus. Never the only place a reason lives. */
  tooltip?: ReactNode;
}

export type ChoiceGroupLayout = "segmented" | "cards";

interface ChoiceGroupBase<T extends string> {
  /** Visible label for the group, sentence case. */
  label: string;
  /** Words added to the accessible name only, e.g. "for Instagram". */
  labelSuffix?: string;
  options: ChoiceOption<T>[];
  /** segmented: one row of buttons; cards: stacked cards with hints. */
  layout?: ChoiceGroupLayout;
  /** Cards per row from the `sm` breakpoint up. Default 1 (stacked). */
  columns?: 1 | 2 | 3;
  /**
   * Disables every option. Options stay focusable (aria-disabled) so keyboard
   * and screen reader users keep their place and hear `disabledReason`.
   */
  disabled?: boolean;
  /** Shown under the group while it is disabled, and read with it. */
  disabledReason?: string;
  /** One line under the options, read with the group. */
  description?: string;
  /** Visually hidden keyboard help read with the group while it is enabled. */
  instructions?: string;
  className?: string;
}

interface SingleChoiceGroupProps<T extends string> extends ChoiceGroupBase<T> {
  multiple?: false;
  value: T | null;
  onChange: (value: T) => void;
}

interface MultipleChoiceGroupProps<T extends string> extends ChoiceGroupBase<T> {
  /** Renders a checkbox group with the same visuals. */
  multiple: true;
  value: T[];
  onChange: (value: T[]) => void;
}

export type ChoiceGroupProps<T extends string> = SingleChoiceGroupProps<T> | MultipleChoiceGroupProps<T>;

const columnClasses: Record<1 | 2 | 3, string> = {
  1: "grid-cols-1",
  2: "grid-cols-1 sm:grid-cols-2",
  3: "grid-cols-1 sm:grid-cols-3",
};

/**
 * A radio group drawn as segmented buttons or option cards (kit 4.10).
 * One tab stop (roving tabindex); arrow keys move focus only; Enter, Space or a
 * click chooses, so passing over an option never chooses it. With `multiple`
 * it is a checkbox group: every option is a tab stop and Space or a click
 * toggles it.
 */
export function ChoiceGroup<T extends string>(props: ChoiceGroupProps<T>) {
  const {
    label,
    labelSuffix,
    options,
    layout = "cards",
    columns = 1,
    disabled = false,
    disabledReason,
    description,
    instructions,
    className,
  } = props;
  const uid = useId();
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const selectedValue = props.multiple ? null : props.value;
  // The option holding the tab stop. Arrows and focus move it without
  // choosing; it returns to the chosen value whenever that changes or focus
  // leaves the group. Tracked by value, so a changed option list never moves
  // it onto a different option.
  const [focusValue, setFocusValue] = useState<T | null>(selectedValue);
  const [prevValue, setPrevValue] = useState<T | null>(selectedValue);
  if (prevValue !== selectedValue) {
    setPrevValue(selectedValue);
    setFocusValue(selectedValue);
  }

  const values = options.map((o) => o.value);
  const focusIndex = focusValue !== null ? values.indexOf(focusValue) : -1;
  const selectedIndex = selectedValue !== null ? values.indexOf(selectedValue) : -1;
  const tabStopIndex = focusIndex >= 0 ? focusIndex : selectedIndex >= 0 ? selectedIndex : 0;

  const labelId = `${uid}-label`;
  const instructionsId = `${uid}-instructions`;
  const groupReasonId = `${uid}-reason`;
  const descriptionId = `${uid}-description`;
  const describedBy =
    [
      description ? descriptionId : null,
      !disabled && instructions ? instructionsId : null,
      disabled && disabledReason ? groupReasonId : null,
    ]
      .filter(Boolean)
      .join(" ") || undefined;

  function isChosen(value: T): boolean {
    return props.multiple ? props.value.includes(value) : props.value === value;
  }

  function choose(option: ChoiceOption<T>) {
    if (disabled) return;
    if (props.multiple) {
      if (props.value.includes(option.value)) {
        // Unticking is always allowed; a disabled reason only blocks adding.
        props.onChange(props.value.filter((v) => v !== option.value));
      } else if (!option.disabledReason) {
        props.onChange([...props.value, option.value]);
      }
      return;
    }
    // Choosing the option that is already chosen changes nothing.
    if (option.disabledReason || props.value === option.value) return;
    props.onChange(option.value);
  }

  // ArrowLeft/ArrowUp -> previous, ArrowRight/ArrowDown -> next, wrapping at
  // the ends. Focus moves only; Enter, Space or a click chooses.
  function moveTo(nextIndex: number) {
    const count = options.length;
    const wrapped = ((nextIndex % count) + count) % count;
    setFocusValue(options[wrapped].value);
    optionRefs.current[wrapped]?.focus();
  }

  function handleKeyDown(e: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (props.multiple) return;
    if (e.key === "Enter" || e.key === " ") {
      // Prevented so the native button click does not choose a second time.
      e.preventDefault();
      choose(options[index]);
      return;
    }
    if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      moveTo(index - 1);
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      moveTo(index + 1);
    }
  }

  const segmented = layout === "segmented";

  return (
    <div className={className}>
      <p id={labelId} className="mb-2 font-body text-label text-graphite">
        {label}
        {labelSuffix ? (
          <>
            {" "}
            <span className="sr-only">{labelSuffix}</span>
          </>
        ) : null}
      </p>
      <div
        role={props.multiple ? "group" : "radiogroup"}
        aria-labelledby={labelId}
        aria-describedby={describedBy}
        aria-disabled={disabled || undefined}
        className={cn(segmented ? "flex flex-wrap gap-2" : cn("grid gap-2", columnClasses[columns]))}
        onBlur={(e) => {
          // Leaving the group puts the tab stop back on the chosen option.
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            setFocusValue(selectedValue);
          }
        }}
      >
        {options.map((option, index) => {
          const chosen = isChosen(option.value);
          const optionDisabled = Boolean(option.disabledReason);
          const optionLabelId = `${uid}-${index}-label`;
          const badgeId = `${uid}-${index}-badge`;
          const hintId = `${uid}-${index}-hint`;
          const reasonId = `${uid}-${index}-reason`;
          const optionDescribedBy =
            [
              option.badge ? badgeId : null,
              option.hint ? hintId : null,
              option.disabledReason ? reasonId : null,
              disabled && disabledReason ? groupReasonId : null,
            ]
              .filter(Boolean)
              .join(" ") || undefined;
          const iconClass = cn("size-4 shrink-0", !segmented && "mt-0.5", optionDisabled && "opacity-40");
          const icon = !option.icon ? null : isValidElement(option.icon) ? (
            <span aria-hidden="true" className={cn("flex shrink-0 items-center gap-1", !segmented && "mt-0.5", optionDisabled && "opacity-40")}>
              {option.icon}
            </span>
          ) : (
            <IconMark icon={option.icon} className={iconClass} />
          );

          const button = (
            <button
              ref={(el) => {
                optionRefs.current[index] = el;
              }}
              type="button"
              role={props.multiple ? "checkbox" : "radio"}
              aria-checked={chosen}
              aria-labelledby={optionLabelId}
              aria-describedby={optionDescribedBy}
              aria-disabled={disabled || optionDisabled || undefined}
              tabIndex={props.multiple ? undefined : index === tabStopIndex ? 0 : -1}
              onFocus={() => setFocusValue(option.value)}
              onClick={() => choose(option)}
              onKeyDown={(e) => handleKeyDown(e, index)}
              className={cn(
                "w-full min-h-11 rounded-none border font-body motion-safe:transition-colors motion-safe:duration-150",
                segmented
                  ? "flex flex-col items-center justify-center px-3 py-2 text-center"
                  : "flex items-start gap-3 p-3 text-left",
                chosen
                  ? "border-ink bg-highlighter text-ink shadow-[inset_0_0_0_1px_var(--color-ink)]"
                  : "border-border bg-white text-ink",
                !chosen && !disabled && !optionDisabled && "hover:border-ink",
                (disabled || optionDisabled) && "cursor-not-allowed",
                disabled && "opacity-40"
              )}
            >
              {props.multiple && (
                <span
                  aria-hidden="true"
                  className={cn(
                    "mt-0.5 flex size-4 shrink-0 items-center justify-center border border-ink",
                    chosen ? "bg-ink text-white" : "bg-white",
                    optionDisabled && "opacity-40"
                  )}
                >
                  {chosen && <Check className="size-3" strokeWidth={3} />}
                </span>
              )}
              {!segmented && icon}
              <span className={cn("flex min-w-0 flex-col gap-0.5", segmented && "items-center")}>
                <span className={cn("flex flex-wrap items-center gap-2", optionDisabled && "opacity-40")}>
                  {segmented && icon}
                  <span id={optionLabelId} className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">
                    {option.label}
                  </span>
                  {option.badge && (
                    <span id={badgeId} className="border border-ink px-1.5 text-xs font-normal leading-5">
                      {option.badge}
                    </span>
                  )}
                </span>
                {option.hint && (
                  <span
                    id={hintId}
                    className={cn("text-xs font-normal text-graphite", optionDisabled && "opacity-40")}
                  >
                    {option.hint}
                  </span>
                )}
                {option.disabledReason && (
                  <span id={reasonId} className="text-xs font-normal text-graphite">
                    {option.disabledReason}
                  </span>
                )}
              </span>
            </button>
          );

          return option.tooltip ? (
            <Tooltip
              key={option.value}
              content={option.tooltip}
              wrapperClassName={cn("flex", segmented && "min-w-0 flex-1 basis-auto")}
            >
              {button}
            </Tooltip>
          ) : (
            <span key={option.value} className={cn("flex", segmented && "min-w-0 flex-1 basis-auto")}>
              {button}
            </span>
          );
        })}
      </div>
      {description && (
        <p id={descriptionId} className="mt-2 font-body text-xs text-graphite text-pretty">
          {description}
        </p>
      )}
      {!disabled && instructions && (
        <p id={instructionsId} className="sr-only">
          {instructions}
        </p>
      )}
      {disabled && disabledReason && (
        <p id={groupReasonId} className="mt-1 font-body text-xs text-graphite">
          {disabledReason}
        </p>
      )}
    </div>
  );
}

function IconMark({ icon: Icon, className }: { icon: ComponentType<{ className?: string }>; className: string }) {
  return (
    <span aria-hidden="true" className="contents">
      <Icon className={className} />
    </span>
  );
}
