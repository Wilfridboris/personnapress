import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { COPIED_DURATION_MS, COPY_BLOCKED_MESSAGE, CodeBlock } from "@/components/ui/CodeBlock";

const VALUE = '{\n  "url": "https://api.example.com/mcp",\n  "name": \'x\'\n}';
const writeText = vi.fn<(text: string) => Promise<void>>();

function setClipboard(value: unknown) {
  Object.defineProperty(navigator, "clipboard", { value, configurable: true });
}

async function click(name = "Copy server URL") {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
}

beforeEach(() => {
  writeText.mockReset().mockResolvedValue(undefined);
  setClipboard({ writeText });
});
afterEach(() => {
  vi.useRealTimers();
  window.getSelection()?.removeAllRanges();
});

describe("CodeBlock", () => {
  it("5a: copies the value exactly, line breaks and quotation marks included", async () => {
    render(<CodeBlock label="Server URL" value={VALUE} />);
    await click();
    expect(writeText).toHaveBeenCalledExactlyOnceWith(VALUE);
  });

  it("keeps the button outside the text and the value out of translation", () => {
    const { container } = render(<CodeBlock label="Server URL" value={VALUE} hint="A hint" />);
    expect(container.querySelector("pre")!.textContent).toBe(VALUE);
    expect(container.querySelector("pre code")).toHaveAttribute("translate", "no");
    expect(container.querySelector("pre button")).toBeNull();
    expect(screen.getByRole("figure", { name: "Server URL" })).toHaveTextContent("A hint");
  });

  it("says Copied for two seconds, keeps focus, then goes back to Copy", async () => {
    vi.useFakeTimers();
    render(<CodeBlock label="Server URL" value={VALUE} />);
    const button = screen.getByRole("button", { name: "Copy server URL" });
    button.focus();
    await click();
    expect(button).toHaveAccessibleName("Copied server URL");
    expect(button).toHaveFocus();
    expect(screen.getByRole("status").textContent).toBe("Copied server URL.");
    act(() => vi.advanceTimersByTime(COPIED_DURATION_MS));
    expect(button).toHaveAccessibleName("Copy server URL");
  });

  it("announces a second copy again", async () => {
    render(<CodeBlock label="Server URL" value={VALUE} />);
    await click();
    const first = screen.getByRole("status").textContent;
    await click("Copied server URL");
    const second = screen.getByRole("status").textContent;
    expect(second).not.toBe(first);
    expect(second!.trim()).toBe("Copied server URL.");
  });

  it.each([
    ["refused", () => setClipboard({ writeText: vi.fn().mockRejectedValue(new Error("denied")) })],
    ["missing", () => setClipboard(undefined)],
  ])("5b: a %s clipboard selects the value, says so, and is not a copy", async (_name, arrange) => {
    arrange();
    const onCopied = vi.fn();
    const { container } = render(<CodeBlock label="Server URL" value={VALUE} onCopied={onCopied} />);
    await click();
    expect(screen.getByRole("alert")).toHaveTextContent(COPY_BLOCKED_MESSAGE);
    expect(window.getSelection()!.toString()).toBe(VALUE);
    expect(onCopied).not.toHaveBeenCalled();
    // A second refusal is a new alert, so it is read out again.
    const first = screen.getByRole("alert");
    await click();
    expect(first).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(COPY_BLOCKED_MESSAGE);
    // Copying that selection by hand is a copy, and the alert has done its job.
    fireEvent.copy(container.querySelector("code")!);
    expect(onCopied).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("drops the alert when the next try works", async () => {
    writeText.mockRejectedValueOnce(new Error("denied"));
    render(<CodeBlock label="Server URL" value={VALUE} />);
    await click();
    expect(screen.getByRole("alert")).toBeInTheDocument();
    await click();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Copied server URL.");
  });

  it("5b: onCopied runs after a button copy, and not for part of the value", async () => {
    const onCopied = vi.fn();
    const { container } = render(<CodeBlock label="Server URL" value={VALUE} onCopied={onCopied} />);
    const text = container.querySelector("code")!.firstChild!;
    const range = document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, 5);
    window.getSelection()!.addRange(range);
    fireEvent.copy(container.querySelector("code")!);
    expect(onCopied).not.toHaveBeenCalled();
    await click();
    expect(onCopied).toHaveBeenCalledTimes(1);
  });

  it("goes back to Copy when the value changes", async () => {
    const { rerender } = render(<CodeBlock label="Server URL" value="one" />);
    await click();
    rerender(<CodeBlock label="Server URL" value="two" />);
    expect(screen.getByRole("button")).toHaveAccessibleName("Copy server URL");
  });

  it("5d: every block's button has its own name", () => {
    render(
      <>
        <CodeBlock label="Server URL" value="a" />
        <CodeBlock label="Authorization header" value="b" />
        <CodeBlock label="Access token" value="c" copyName="your token" />
      </>,
    );
    const names = screen.getAllByRole("button").map((b) => b.textContent);
    expect(new Set(names).size).toBe(3);
    expect(screen.getByRole("button", { name: "Copy authorization header" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy your token" })).toBeInTheDocument();
  });

  it("5e: works by keyboard alone", async () => {
    const user = userEvent.setup();
    setClipboard({ writeText });
    render(<CodeBlock label="Server URL" value={VALUE} />);
    await user.tab();
    expect(screen.getByRole("button")).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(writeText).toHaveBeenCalledWith(VALUE);
  });
});
