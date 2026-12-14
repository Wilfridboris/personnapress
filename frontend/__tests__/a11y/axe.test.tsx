import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { expectNoSeriousViolations, seriousViolations } from "./axe";

describe("axe helper", () => {
  it("passes a clean fragment", async () => {
    const { container } = render(
      <main>
        <h1>Content</h1>
        <button type="button">Create</button>
      </main>,
    );
    await expectNoSeriousViolations(container);
  });

  it("reports a serious violation", async () => {
    const { container } = render(
      <main>
        <button id="nameless" type="button" />
      </main>,
    );
    const violations = await seriousViolations(container);
    expect(violations.map((v) => v.id)).toContain("button-name");
    const failure = await expectNoSeriousViolations(container).then(
      () => null,
      (e: Error) => e.message,
    );
    // The message names the rule, its impact and the failing node's selector.
    expect(failure).toMatch(/button-name \((serious|critical)\)/);
    expect(failure).toMatch(/\n\s+#nameless\n/);
  });

  it("refuses to disable a rule that would fire, without a reason", async () => {
    const { container } = render(
      <main>
        <button type="button" />
      </main>,
    );
    await expect(seriousViolations(container, { disable: ["button-name"] })).rejects.toThrow(/reason/);
  });

  it("disables a rule for a written reason", async () => {
    const { container } = render(
      <main>
        <button type="button" />
      </main>,
    );
    const violations = await seriousViolations(container, {
      disable: ["button-name"],
      reason: "Helper test: proves a documented false positive can be switched off.",
    });
    expect(violations.map((v) => v.id)).not.toContain("button-name");
  });
});
