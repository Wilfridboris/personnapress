import type { ReactNode } from "react";
import { CircleAlert } from "lucide-react";
import { cn } from "@/lib/utils";

export interface FieldErrorProps {
  /** Referenced by the control's aria-describedby. */
  id: string;
  children: ReactNode;
  className?: string;
}

/**
 * Danger text directly under a control. Not a live region: on submit, focus
 * moves to the first invalid control, which reads this through aria-describedby.
 */
export function FieldError({ id, children, className }: FieldErrorProps) {
  return (
    <p id={id} className={cn("mt-1 flex items-start gap-1.5 font-body text-[13px] leading-[1.4] text-danger", className)}>
      <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      <span className="text-pretty">{children}</span>
    </p>
  );
}
