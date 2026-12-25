import { accessLevelLabel } from "@/lib/aiAgents";
import type { AgentTokenScope } from "@/lib/types";

/** The level in words: a label, not a status. */
export function AccessLevelTag({ scope }: { scope: AgentTokenScope }) {
  return (
    <span className="border border-ink px-1.5 font-body text-xs leading-5 text-ink">{accessLevelLabel(scope)}</span>
  );
}

/** Facts on one line with full stops from md up, one per line below. */
export function AccessFacts({ items }: { items: string[] }) {
  return (
    <p className="mt-1 font-body text-[0.8125rem] leading-normal text-graphite [overflow-wrap:anywhere]">
      {items.map((item) => (
        <span key={item} className="block md:inline">
          {item}
          <span className="max-md:hidden">. </span>
        </span>
      ))}
    </p>
  );
}
