import axe from "axe-core";

/**
 * WCAG 2.2 AA check for rendered pages (batch 15, s43).
 *
 * Runs axe-core on a rendered container and fails on any serious or critical
 * violation. Colour contrast is off here because jsdom does not compute
 * styles; it is checked once in a real browser instead. Any other rule may be
 * disabled only for a genuine false positive, with the reason written down.
 */

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const FAILING_IMPACTS = new Set(["serious", "critical"]);

export interface AxeCheckOptions {
  /** Extra rule ids to disable, for genuine false positives only. */
  disable?: string[];
  /** Why the extra rules are disabled. Required when `disable` is given. */
  reason?: string;
}

export function formatViolations(violations: axe.Result[]): string {
  return violations
    .map((v) => {
      const nodes = v.nodes
        .map((n) => `    ${n.target.join(" ")}\n      ${n.failureSummary?.replace(/\n/g, "\n      ") ?? ""}`)
        .join("\n");
      return `${v.id} (${v.impact}): ${v.help}\n${nodes}`;
    })
    .join("\n\n");
}

export async function seriousViolations(
  container: Element,
  options: AxeCheckOptions = {},
): Promise<axe.Result[]> {
  if (options.disable?.length && !options.reason) {
    throw new Error("Give a reason when disabling axe rules.");
  }
  const rules: Record<string, { enabled: boolean }> = { "color-contrast": { enabled: false } };
  for (const id of options.disable ?? []) rules[id] = { enabled: false };

  const results = await axe.run(container, {
    runOnly: { type: "tag", values: TAGS },
    rules,
    resultTypes: ["violations"],
  });
  return results.violations.filter((v) => v.impact && FAILING_IMPACTS.has(v.impact));
}

export async function expectNoSeriousViolations(
  container: Element,
  options: AxeCheckOptions = {},
): Promise<void> {
  const violations = await seriousViolations(container, options);
  if (violations.length > 0) {
    throw new Error(`Serious or critical accessibility violations:\n\n${formatViolations(violations)}`);
  }
}
