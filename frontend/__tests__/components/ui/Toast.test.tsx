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

  it("keeps the two-argument call working and closes after 5 s", () => {
    addToast("Saved.", "success");
    expect(screen.getByRole("status")).toHaveTextContent("Saved.");
    expect(toastEl("Saved.")).not.toHaveAttribute("role");
    act(() => vi.advanceTimersByTime(4999));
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
