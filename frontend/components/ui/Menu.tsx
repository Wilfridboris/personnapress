"use client";

import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { MoreHorizontal, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export interface MenuItem {
  /** Stable key; also used in test ids. */
  id: string;
  label: string;
  icon?: LucideIcon;
  onSelect: () => void;
  /**
   * Why the item cannot be chosen now. The item stays focusable with
   * aria-disabled and shows the reason under its label.
   */
  disabledReason?: string;
  /** `danger` colours a destructive item (Remove). */
  tone?: "default" | "danger";
}

export interface MenuProps {
  /** Accessible name of the trigger button, e.g. "Options for image 2, Spring banner". */
  label: string;
  items: MenuItem[];
  /** The trigger's icon; `MoreHorizontal` by default. */
  icon?: LucideIcon;
  /** Which edge of the trigger the menu lines up with. */
  align?: "start" | "end";
  className?: string;
  /** Extra content shown in the trigger after the icon (rarely needed). */
  children?: ReactNode;
}

const ITEM_SELECTOR = '[role="menuitem"]';

/**
 * Kit `Menu`: a 44px icon button that opens a `role="menu"` of actions (the
 * ClientSwitcher pattern). Up, Down, Home and End move focus and wrap; Enter
 * and Space choose; Esc closes and returns focus to the button; Tab closes
 * and moves on from the button. An unavailable item keeps focus with
 * aria-disabled and states its reason in text.
 */
export function Menu({ label, items, icon: Icon = MoreHorizontal, align = "end", className, children }: MenuProps) {
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const openFocusRef = useRef<"first" | "last">("first");
  const menuId = useId();
  // The edge the open menu lines up with: `align`, flipped when it would
  // leave the viewport (a menu near the right edge, a narrow phone).
  const [placed, setPlaced] = useState<"start" | "end">(align);

  useLayoutEffect(() => {
    if (!isOpen) return;
    const menu = menuRef.current;
    if (!menu || typeof window === "undefined") return;
    const rect = menu.getBoundingClientRect();
    const viewport = window.innerWidth || document.documentElement.clientWidth;
    if (placed === "start" && rect.right > viewport) setPlaced("end");
    else if (placed === "end" && rect.left < 0) setPlaced("start");
  }, [isOpen, align, placed]);

  // Outside press closes without moving focus; Esc closes and refocuses the button.
  useEffect(() => {
    if (!isOpen) return;
    function handleMouseDown(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) setIsOpen(false);
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setIsOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("mousedown", handleMouseDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen]);

  // On open, focus the first (or last) item.
  useEffect(() => {
    if (!isOpen) return;
    const found = menuRef.current?.querySelectorAll<HTMLElement>(ITEM_SELECTOR);
    if (!found || found.length === 0) return;
    (openFocusRef.current === "last" ? found[found.length - 1] : found[0]).focus();
    openFocusRef.current = "first";
  }, [isOpen]);

  function choose(item: MenuItem) {
    if (item.disabledReason) return;
    setIsOpen(false);
    // Focus goes back to the button first, so a dialog the action opens
    // returns focus there when it closes.
    triggerRef.current?.focus();
    item.onSelect();
  }

  function handleTriggerKeyDown(e: ReactKeyboardEvent<HTMLButtonElement>) {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !isOpen) {
      e.preventDefault();
      openFocusRef.current = e.key === "ArrowUp" ? "last" : "first";
      setPlaced(align);
      setIsOpen(true);
    }
  }

  function handleMenuKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    const found = Array.from(menuRef.current?.querySelectorAll<HTMLElement>(ITEM_SELECTOR) ?? []);
    if (found.length === 0) return;
    const index = found.indexOf(document.activeElement as HTMLElement);
    let next: HTMLElement | undefined;
    switch (e.key) {
      case "ArrowDown":
        next = found[(index + 1) % found.length];
        break;
      case "ArrowUp":
        next = found[index <= 0 ? found.length - 1 : index - 1];
        break;
      case "Home":
        next = found[0];
        break;
      case "End":
        next = found[found.length - 1];
        break;
      case "Escape":
        // Handled here, so a Dialog around the menu does not close too.
        e.preventDefault();
        e.stopPropagation();
        setIsOpen(false);
        triggerRef.current?.focus();
        return;
      case "Tab":
        // Close and let Tab move on from the button.
        setIsOpen(false);
        triggerRef.current?.focus();
        return;
      default:
        return;
    }
    e.preventDefault();
    next?.focus();
  }

  return (
    <div ref={containerRef} className={cn("relative inline-flex", className)}>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-controls={isOpen ? menuId : undefined}
        onClick={() => {
          openFocusRef.current = "first";
          if (!isOpen) setPlaced(align);
          setIsOpen(!isOpen);
        }}
        onKeyDown={handleTriggerKeyDown}
        className={cn(
          "inline-flex size-11 items-center justify-center gap-1 rounded-none border border-transparent text-ink",
          "transition-colors duration-150 motion-reduce:transition-none hover:bg-paper",
          isOpen && "border-ink bg-paper",
        )}
      >
        <Icon className="size-5 shrink-0" aria-hidden="true" />
        {children}
      </button>

      {isOpen && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={label}
          data-align={placed}
          onKeyDown={handleMenuKeyDown}
          className={cn(
            "absolute top-full z-50 mt-1 w-64 max-w-[calc(100vw-1rem)] border border-ink bg-paper py-1 shadow-brutal",
            placed === "end" ? "right-0" : "left-0",
          )}
        >
          {items.map((item) => (
            <MenuRow key={item.id} item={item} onChoose={() => choose(item)} />
          ))}
        </div>
      )}
    </div>
  );
}

function MenuRow({ item, onChoose }: { item: MenuItem; onChoose: () => void }) {
  const reasonId = useId();
  const ItemIcon = item.icon;
  const disabled = !!item.disabledReason;
  return (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      data-menu-item={item.id}
      aria-disabled={disabled || undefined}
      aria-describedby={disabled ? reasonId : undefined}
      onClick={onChoose}
      className={cn(
        "flex w-full min-h-[44px] items-start gap-2 rounded-none border-l-2 border-transparent px-3 py-2 text-left text-sm",
        "transition-colors duration-150 motion-reduce:transition-none",
        "focus:outline-2 focus:outline-solid focus:-outline-offset-2 focus:outline-ink",
        disabled
          ? "cursor-not-allowed text-graphite"
          : cn("hover:bg-highlighter", item.tone === "danger" ? "text-danger" : "text-ink"),
      )}
    >
      {ItemIcon && <ItemIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
      <span className="min-w-0">
        <span className="block">{item.label}</span>
        {disabled && (
          <span id={reasonId} className="mt-0.5 block text-xs text-graphite">
            {item.disabledReason}
          </span>
        )}
      </span>
    </button>
  );
}
