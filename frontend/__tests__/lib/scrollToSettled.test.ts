import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { scrollToSettled } from "@/lib/scrollToSettled";

describe("scrollToSettled", () => {
  let grow: () => void;
  const disconnect = vi.fn();
  const section = document.createElement("section");
  const scroll = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    section.scrollIntoView = scroll;
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          grow = callback;
        }
        observe() {}
        disconnect = disconnect;
      },
    );
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("follows the section while the page grows, until it is settled", () => {
    scrollToSettled(section);
    grow();
    expect(scroll).toHaveBeenCalledTimes(2);
    expect(disconnect).not.toHaveBeenCalled();
    vi.advanceTimersByTime(3000);
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it("stops as soon as the person does anything", () => {
    scrollToSettled(section);
    window.dispatchEvent(new Event("wheel"));
    expect(disconnect).toHaveBeenCalledTimes(1);
  });
});
