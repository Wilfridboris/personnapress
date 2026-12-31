/** Story 32-6: the saves of one post, one after another. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SAVE_TIME_LIMIT_MS, inPostQueue } from "@/lib/postQueue";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("inPostQueue", () => {
  it("a save without an answer fails after 30 seconds, and the next one runs", async () => {
    let late: (value: string) => void = () => undefined;
    const signals: AbortSignal[] = [];
    const written: string[] = [];
    const hanging = inPostQueue("c1", "youtube", async (signal) => {
      signals.push(signal);
      const answer = await new Promise<string>((resolve) => (late = resolve));
      if (!signal.aborted) written.push(answer);
      return answer;
    });
    const failed = vi.fn();
    hanging.catch(failed);
    const next = vi.fn(async (signal: AbortSignal) => {
      signals.push(signal);
      written.push("newer");
      return "newer";
    });
    const second = inPostQueue("c1", "youtube", next);

    await vi.advanceTimersByTimeAsync(SAVE_TIME_LIMIT_MS - 1);
    expect(failed).not.toHaveBeenCalled();
    expect(next).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(SAVE_TIME_LIMIT_MS).toBe(30_000);
    expect(failed).toHaveBeenCalledTimes(1);
    expect(await second).toBe("newer");

    // The first one answers after all: it knows that it is too late.
    late("older");
    await vi.advanceTimersByTimeAsync(0);
    expect(signals.map((signal) => signal.aborted)).toEqual([true, false]);
    expect(written).toEqual(["newer"]);
  });

  it("the saves of another post do not wait", async () => {
    void inPostQueue("c2", "youtube", () => new Promise(() => undefined)).catch(() => undefined);
    expect(await inPostQueue("c3", "youtube", async () => "saved")).toBe("saved");
  });
});
