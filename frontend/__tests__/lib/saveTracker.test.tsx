import { describe, it, expect, vi, afterEach } from "vitest";
import { useState } from "react";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { SaveTracker } from "@/lib/saveTracker";
import { useAutosave, AUTOSAVE_DELAY_MS } from "@/hooks/useAutosave";
import { SaveStatus, SAVED_FADE_MS, SAVED_ANNOUNCE_GAP_MS } from "@/components/ui/SaveStatus";

afterEach(() => {
  vi.useRealTimers();
});

describe("SaveTracker", () => {
  it("summarises the fields: saving, then saved with a count", () => {
    const tracker = new SaveTracker();
    const flush = vi.fn().mockResolvedValue(true);
    tracker.set("a", { status: "saving", flush });
    expect(tracker.getSummary()).toMatchObject({ status: "saving", unsaved: true });
    tracker.markSaved("a");
    expect(tracker.getSummary()).toMatchObject({ status: "saved", savedCount: 1, unsaved: false });
  });

  it("reports an error while any field failed, and retries only the failed ones", async () => {
    const tracker = new SaveTracker();
    const failed = vi.fn().mockResolvedValue(true);
    const waiting = vi.fn().mockResolvedValue(true);
    tracker.set("a", { status: "error", flush: failed });
    tracker.set("b", { status: "dirty", flush: waiting });
    expect(tracker.getSummary().status).toBe("error");
    await tracker.retryFailed();
    expect(failed).toHaveBeenCalled();
    expect(waiting).not.toHaveBeenCalled();
    expect(await tracker.flushAll()).toBe(true);
    expect(waiting).toHaveBeenCalled();
  });

  it("releases a field only for the instance that owns it", () => {
    const tracker = new SaveTracker();
    const mine = vi.fn();
    const theirs = vi.fn();
    tracker.set("a", { status: "dirty", flush: theirs });
    tracker.release("a", mine);
    expect(tracker.hasUnsaved()).toBe(true);
    tracker.release("a", theirs);
    expect(tracker.hasUnsaved()).toBe(false);
  });
});

describe("useAutosave", () => {
  it("saves 800 ms after the last edit, once", async () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    const save = vi.fn().mockResolvedValue(true);
    const { rerender } = renderHook((props: { value: string }) =>
      useAutosave({ id: "f", tracker, dirty: props.value !== "", version: props.value, save }),
      { initialProps: { value: "a" } },
    );
    act(() => vi.advanceTimersByTime(AUTOSAVE_DELAY_MS - 100));
    rerender({ value: "ab" });
    act(() => vi.advanceTimersByTime(AUTOSAVE_DELAY_MS - 100));
    expect(save).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("keeps a refused value as Not saved until it changes", async () => {
    const tracker = new SaveTracker();
    const save = vi.fn().mockResolvedValue(false);
    const { result } = renderHook(() => useAutosave({ id: "f", tracker, dirty: true, version: "a", save }));
    let ok = true;
    await act(async () => {
      ok = await result.current.flush();
    });
    expect(ok).toBe(false);
    expect(tracker.status("f")).toBe("error");
  });

  it("keeps unsaved text as Not saved when the field turns read-only, and Approve sees it", async () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    const save = vi.fn().mockResolvedValue(true);
    const { rerender } = renderHook(
      (props: { enabled: boolean }) =>
        useAutosave({ id: "f", tracker, dirty: true, version: "typed", save, enabled: props.enabled }),
      { initialProps: { enabled: true } },
    );
    expect(tracker.status("f")).toBe("dirty");
    // Published (or retrying) before the 800 ms wait ended.
    rerender({ enabled: false });
    expect(tracker.status("f")).toBe("error");
    expect(tracker.hasUnsaved()).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(AUTOSAVE_DELAY_MS * 2);
    });
    expect(save).not.toHaveBeenCalled();
    let ok = true;
    await act(async () => {
      ok = await tracker.flushAll();
    });
    expect(ok).toBe(false);
    expect(tracker.status("f")).toBe("error");
  });

  it("saves on blur (flush) before the 800 ms wait ends", async () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    const save = vi.fn().mockResolvedValue(true);
    function CardField() {
      const [value, setValue] = useState("");
      const { flush } = useAutosave({ id: "post-text-linkedin", tracker, dirty: value !== "", version: value, save });
      return (
        <textarea aria-label="Post text" value={value} onChange={(e) => setValue(e.target.value)} onBlur={() => void flush()} />
      );
    }
    render(<CardField />);
    const field = screen.getByRole("textbox", { name: "Post text" });
    fireEvent.change(field, { target: { value: "Hello" } });
    act(() => vi.advanceTimersByTime(100));
    expect(save).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.blur(field);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(save).toHaveBeenCalledTimes(1);
    expect(tracker.hasUnsaved()).toBe(false);
    // The timer does not save it a second time.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(AUTOSAVE_DELAY_MS);
    });
    expect(save).toHaveBeenCalledTimes(1);
  });
});

describe("SaveStatus", () => {
  it("shows nothing idle, Saving, Saved, then the time", () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    render(<SaveStatus tracker={tracker} />);
    expect(screen.queryByText(/sav/i)).toBeNull();
    act(() => tracker.set("a", { status: "saving", flush: vi.fn() }));
    expect(screen.getByText("Saving")).toBeInTheDocument();
    act(() => tracker.markSaved("a", new Date(2026, 11, 11, 10, 42)));
    expect(screen.getByText("Saved")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(SAVED_FADE_MS));
    expect(screen.getByText(/^Saved at /)).toBeInTheDocument();
  });

  it("offers Retry after a failed save and announces Not saved", () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    const flush = vi.fn().mockResolvedValue(true);
    render(<SaveStatus tracker={tracker} />);
    act(() => tracker.fail("a", flush));
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByRole("status")).toHaveTextContent("Not saved.");
    act(() => screen.getByRole("button", { name: "Retry" }).click());
    expect(flush).toHaveBeenCalled();
  });

  /** The live region's current announcement node (a new node is a new announcement). */
  const said = () => screen.getByRole("status").firstElementChild;

  it("announces Not saved on every failure: a failed Retry and a second field included", async () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    // Retry runs the field's save again, which fails again.
    const flushA = vi.fn(async () => {
      tracker.set("a", { status: "saving", flush: flushA });
      tracker.fail("a", flushA);
      return false;
    });
    render(<SaveStatus tracker={tracker} />);
    act(() => tracker.fail("a", flushA));
    act(() => vi.advanceTimersByTime(1));
    const first = said();
    expect(first).toHaveTextContent("Not saved.");

    // A second field fails while the page already shows Not saved.
    act(() => tracker.fail("b", vi.fn().mockResolvedValue(false)));
    act(() => vi.advanceTimersByTime(1));
    const second = said();
    expect(second).toHaveTextContent("Not saved.");
    expect(second).not.toBe(first);

    // A failed Retry.
    await act(async () => {
      screen.getByRole("button", { name: "Retry" }).click();
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(flushA).toHaveBeenCalled();
    const third = said();
    expect(third).toHaveTextContent("Not saved.");
    expect(third).not.toBe(second);
  });

  it("announces Saved at most once per 10 s", () => {
    vi.useFakeTimers();
    const tracker = new SaveTracker();
    render(<SaveStatus tracker={tracker} />);
    act(() => tracker.markSaved("a"));
    act(() => vi.advanceTimersByTime(1));
    const first = said();
    expect(first).toHaveTextContent("Saved.");

    // A second save 5 s later is shown but not read out again.
    act(() => vi.advanceTimersByTime(5_000));
    act(() => tracker.markSaved("b"));
    act(() => vi.advanceTimersByTime(1));
    expect(said()).toBe(first);

    // Once 10 s have passed since the last announcement, the next save is read out.
    act(() => vi.advanceTimersByTime(SAVED_ANNOUNCE_GAP_MS - 5_000));
    act(() => tracker.markSaved("c"));
    act(() => vi.advanceTimersByTime(1));
    expect(said()).toHaveTextContent("Saved.");
    expect(said()).not.toBe(first);
  });
});
