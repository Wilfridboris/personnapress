import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { ToastContainer } from "@/components/ui/Toast";
import { removeToast, useUIStore } from "@/lib/stores/useUIStore";

function toastEl(text: string): HTMLElement {
  return screen.getByText(text).closest<HTMLElement>("[data-toast-id]")!;
}

function addToast(...args: Parameters<ReturnType<typeof useUIStore.getState>["addToast"]>) {
  let id = "";
  act(() => {
    id = useUIStore.getState().addToast(...args);
  });
  return id;
}

describe("Toast", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useUIStore.setState({ toasts: [] });
    render(<ToastContainer />);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("wraps a message without spaces", () => {
    addToast(`${"x".repeat(80)} disconnected.`, "success");
    expect(screen.getByText(/disconnected\./)).toHaveClass("min-w-0", "[overflow-wrap:anywhere]");
  });

  it("keeps the two-argument call working and closes a success toast after 6 s", () => {
    addToast("Saved.", "success");
    expect(screen.getByRole("status")).toHaveTextContent("Saved.");
    expect(toastEl("Saved.")).not.toHaveAttribute("role");
    act(() => vi.advanceTimersByTime(5999));
    expect(screen.queryByText("Saved.")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText("Saved.")).not.toBeInTheDocument();
  });

  it("puts errors in the alert region and the rest in the polite status region", () => {
    const alert = screen.getByRole("alert");
    const status = screen.getByRole("status");
    // Both regions exist before any toast, so additions are announced.
    expect(status).toHaveAttribute("aria-live", "polite");
    addToast("Broke.", "error");
    addToast("Note.", "info");
    expect(alert).toHaveTextContent("Broke.");
    expect(alert).not.toHaveTextContent("Note.");
    expect(status).toHaveTextContent("Note.");
    expect(toastEl("Broke.")).not.toHaveAttribute("role");
  });

  it("opens another website in a new tab, and says so", () => {
    addToast("Remove it there too.", "info", { duration: null, action: { label: "Open it", href: "https://example.com/x" } });
    const link = screen.getByRole("link", { name: "Open it, opens in a new tab" });
    expect(link).toHaveAttribute("href", "https://example.com/x");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("closes an info toast after 6 s", () => {
    addToast("Note.");
    act(() => vi.advanceTimersByTime(5999));
    expect(screen.getByText("Note.")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText("Note.")).not.toBeInTheDocument();
  });

  it("keeps an error until it is dismissed", () => {
    addToast("Broke.", "error");
    act(() => vi.advanceTimersByTime(60 * 60 * 1000));
    expect(screen.getByText("Broke.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Broke.")).not.toBeInTheDocument();
  });

  it("keeps an error that is hovered then left", () => {
    addToast("Broke.", "error");
    const toast = toastEl("Broke.");
    fireEvent.mouseEnter(toast);
    fireEvent.mouseLeave(toast);
    act(() => vi.advanceTimersByTime(60_000));
    expect(screen.getByText("Broke.")).toBeInTheDocument();
  });

  it("gives an undo toast 10 s", () => {
    addToast("Post removed", "info", { action: { label: "Undo", kind: "undo", onClick: vi.fn() } });
    act(() => vi.advanceTimersByTime(9999));
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("does not treat a label of Undo as an undo toast without kind", () => {
    addToast("Restored", "info", { action: { label: "Undo", onClick: vi.fn() } });
    act(() => vi.advanceTimersByTime(6000));
    expect(screen.queryByText("Restored")).not.toBeInTheDocument();
  });

  it("replaces a toast with the same message and type instead of stacking it", () => {
    const first = addToast("Upload failed.", "error");
    addToast("Upload failed.", "error");
    addToast("Upload failed.", "info");
    expect(screen.getAllByText("Upload failed.")).toHaveLength(2);
    const state = useUIStore.getState().toasts;
    expect(state.map((t) => t.type)).toEqual(["error", "info"]);
    expect(state.some((t) => t.id === first)).toBe(false);
  });

  it("keeps separate undo toasts for separate removals", () => {
    addToast("Post removed", "info", { action: { label: "Undo", kind: "undo", onClick: vi.fn() } });
    addToast("Post removed", "info", { action: { label: "Undo", kind: "undo", onClick: vi.fn() } });
    expect(screen.getAllByRole("button", { name: "Undo" })).toHaveLength(2);
  });

  it("shows at most 3 toasts, dropping the oldest", () => {
    addToast("One.", "error");
    addToast("Two.", "error");
    addToast("Three.", "info");
    addToast("Four.", "success");
    expect(screen.queryByText("One.")).not.toBeInTheDocument();
    expect(screen.getByText("Two.")).toBeInTheDocument();
    expect(screen.getByText("Three.")).toBeInTheDocument();
    expect(screen.getByText("Four.")).toBeInTheDocument();
    expect(useUIStore.getState().toasts).toHaveLength(3);
  });

  it("lets a caller keep a toast with duration null, or close an error with a duration", () => {
    addToast("Stays.", "info", { duration: null });
    addToast("Goes.", "error", { duration: 3000 });
    act(() => vi.advanceTimersByTime(3000));
    expect(screen.queryByText("Goes.")).not.toBeInTheDocument();
    act(() => vi.advanceTimersByTime(60_000));
    expect(screen.getByText("Stays.")).toBeInTheDocument();
  });

  it("renders an href action as a link that also closes the toast", () => {
    addToast("2 days left on your trial.", "info", { action: { label: "See plans", href: "/account#choose-plan" } });
    const link = screen.getByRole("link", { name: "See plans" });
    expect(link).toHaveAttribute("href", "/account#choose-plan");
    expect(link).toHaveClass("min-h-[44px]");
    fireEvent.click(link);
    expect(screen.queryByText("2 days left on your trial.")).not.toBeInTheDocument();
  });

  it("marks dark toasts as ink surfaces for the white focus outline", () => {
    addToast("Broke.", "error");
    addToast("Saved.", "success");
    addToast("Note.", "info");
    expect(toastEl("Broke.")).toHaveAttribute("data-surface", "ink");
    expect(toastEl("Saved.")).toHaveAttribute("data-surface", "ink");
    expect(toastEl("Note.")).toHaveAttribute("data-surface", "light");
  });

  it("returns the id, and removeToast closes it from outside", () => {
    const id = addToast("Bye.");
    expect(id).toBeTruthy();
    act(() => removeToast(id));
    expect(screen.queryByText("Bye.")).not.toBeInTheDocument();
  });

  it("runs the action and closes the toast", () => {
    const onClick = vi.fn();
    addToast("Post removed", "info", { action: { label: "Undo", onClick }, duration: 8000 });
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("honours a custom duration", () => {
    addToast("Post removed", "info", { duration: 8000 });
    act(() => vi.advanceTimersByTime(7999));
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("pauses while hovered and resumes with the time left", () => {
    addToast("Post removed", "info", { duration: 8000 });
    const toast = toastEl("Post removed");
    act(() => vi.advanceTimersByTime(3000));
    fireEvent.mouseEnter(toast);
    act(() => vi.advanceTimersByTime(20_000));
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    fireEvent.mouseLeave(toast);
    act(() => vi.advanceTimersByTime(4999));
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("pauses while focus is inside it", () => {
    addToast("Post removed", "info", { action: { label: "Undo", onClick: vi.fn() }, duration: 8000 });
    const undo = screen.getByRole("button", { name: "Undo" });
    act(() => undo.focus());
    act(() => vi.advanceTimersByTime(20_000));
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    act(() => undo.blur());
    act(() => vi.advanceTimersByTime(8000));
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("has a 44px close button named Dismiss", () => {
    addToast("Hello.");
    const close = screen.getByRole("button", { name: "Dismiss" });
    expect(close.className).toContain("min-h-[44px]");
    expect(close.className).toContain("min-w-[44px]");
    expect(close.className).not.toContain("-mr-2");
    fireEvent.click(close);
    expect(screen.queryByText("Hello.")).not.toBeInTheDocument();
  });
});
