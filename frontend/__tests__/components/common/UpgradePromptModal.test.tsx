import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, fireEvent, act, within } from "@testing-library/react";
import { UpgradePromptModal } from "@/components/common/UpgradePromptModal";
import { useUIStore } from "@/lib/stores/useUIStore";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

function Page() {
  return (
    <>
      <button type="button" onClick={() => useUIStore.getState().showUpgradePrompt("Your plan does not include this.")}>
        Generate
      </button>
      <UpgradePromptModal />
    </>
  );
}

beforeEach(() => {
  act(() => {
    useUIStore.setState({ upgradePromptMessage: null });
  });
});

describe("UpgradePromptModal (Kit 4.4)", () => {
  it("shows the message with See plans linking to the plan picker, focused on open", () => {
    render(<Page />);
    const trigger = screen.getByRole("button", { name: "Generate" });
    trigger.focus();
    act(() => fireEvent.click(trigger));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Subscription required" })).toBeInTheDocument();
    expect(within(dialog).getByText("Your plan does not include this.")).toBeInTheDocument();
    const seePlans = within(dialog).getByRole("link", { name: "See plans" });
    expect(seePlans).toHaveAttribute("href", CHOOSE_PLAN_HREF);
    expect(seePlans).toHaveFocus();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(within(dialog).queryByText("Subscribe")).not.toBeInTheDocument();
  });

  it("uses the small size", () => {
    act(() => {
      useUIStore.setState({ upgradePromptMessage: "Upgrade to continue." });
    });
    render(<UpgradePromptModal />);
    expect(screen.getByRole("dialog").querySelector("[data-dialog-panel]")).toHaveClass("max-w-[400px]");
  });

  it("returns focus to the opener on Esc", () => {
    render(<Page />);
    const trigger = screen.getByRole("button", { name: "Generate" });
    trigger.focus();
    act(() => fireEvent.click(trigger));
    act(() => fireEvent.keyDown(document, { key: "Escape" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(useUIStore.getState().upgradePromptMessage).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("hides the prompt when See plans is followed", () => {
    act(() => {
      useUIStore.setState({ upgradePromptMessage: "Upgrade to continue." });
    });
    render(<UpgradePromptModal />);
    act(() => fireEvent.click(screen.getByRole("link", { name: "See plans" })));
    expect(useUIStore.getState().upgradePromptMessage).toBeNull();
  });
});
