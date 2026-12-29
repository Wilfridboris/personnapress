import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { SchedulePicker } from "@/components/campaigns/SchedulePicker";

afterEach(cleanup);

describe("SchedulePicker with a time for each destination", () => {
  const rows = [
    { platform: "threads", label: "Threads Post", account: "@fernhill X Files", value: "" },
    { platform: "facebook_page", label: "Facebook Post", value: "2099-01-05T09:00", error: "Not connected." },
  ];
  const show = (separate?: object) =>
    render(
      <SchedulePicker
        value=""
        onChange={vi.fn()}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
        confirmLabel="Save times"
        isSubmitting={false}
        separate={separate as never}
        error="The server said no."
      />,
    );

  it("names the platform of every row, with the account next to it", () => {
    show({ on: true, onToggle: vi.fn(), rows, onRowChange: vi.fn() });
    expect(screen.getByLabelText(/^Threads Post\s*@fernhill X Files$/)).toHaveAccessibleDescription("Choose a time");
    expect(screen.getByLabelText("Facebook Post")).toHaveAccessibleDescription("Not connected.");
    expect(screen.getByRole("alert")).toHaveTextContent("The server said no.");
  });

  it("says why it waits under both buttons, so Cancel stays where it is", () => {
    show({ on: true, onToggle: vi.fn(), rows: [rows[0]], onRowChange: vi.fn() });
    const save = screen.getByRole("button", { name: "Save times" });
    const cancel = screen.getByRole("button", { name: "Cancel" });
    const reason = screen.getByText("Threads Post needs a time");
    expect(save).toHaveAttribute("aria-disabled", "true");
    expect(save).toHaveAccessibleDescription("Threads Post needs a time");
    // The two buttons are neighbours; the reason has a line of its own after them.
    expect(save.nextElementSibling).toBe(cancel);
    expect(save.parentElement).not.toContainElement(reason);
    expect(cancel.compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("has no switch where only one thing can have a time", () => {
    show();
    expect(screen.queryByRole("switch")).toBeNull();
  });
});
