import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { StrictMode } from "react";
import { render, act, cleanup } from "@testing-library/react";
import { resetStickyFootersForTest, useStickyFooter } from "@/hooks/useStickyFooter";

const observers: { callback: ResizeObserverCallback; targets: Element[]; disconnected: boolean }[] = [];

class FakeResizeObserver {
  private entry: (typeof observers)[number];
  constructor(callback: ResizeObserverCallback) {
    this.entry = { callback, targets: [], disconnected: false };
    observers.push(this.entry);
  }
  observe(target: Element) {
    this.entry.targets.push(target);
  }
  unobserve() {}
  disconnect() {
    this.entry.disconnected = true;
  }
}

function setHeight(el: Element, px: number) {
  Object.defineProperty(el, "offsetHeight", { configurable: true, value: px });
}

/** jsdom has no layout: each bar stubs its offsetHeight. */
function Bar({ footerRef, height, testId }: { footerRef: (el: HTMLElement | null) => void; height: number; testId: string }) {
  return (
    <div
      data-testid={testId}
      ref={(el) => {
        if (el) setHeight(el, height);
        footerRef(el);
      }}
    />
  );
}

function Page({ state }: { state: "approved" | "scheduled" | "none" }) {
  const ref = useStickyFooter();
  if (state === "approved") return <Bar footerRef={ref} height={72} testId="approved" />;
  if (state === "scheduled") return <Bar footerRef={ref} height={120} testId="scheduled" />;
  return <p>No bar</p>;
}

function toastBottom(): string {
  return document.documentElement.style.getPropertyValue("--toast-bottom");
}

beforeEach(() => {
  observers.length = 0;
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  resetStickyFootersForTest();
});

afterEach(() => {
  cleanup();
  resetStickyFootersForTest();
  vi.unstubAllGlobals();
});

function TwoBars({ first, second }: { first: boolean; second: boolean }) {
  return (
    <>
      {first && <Page state="approved" />}
      {second && <Page state="scheduled" />}
    </>
  );
}

describe("useStickyFooter", () => {
  it("sets --toast-bottom to the bar height plus 16px while mounted and clears it on unmount", () => {
    const { unmount } = render(<Page state="approved" />);
    expect(toastBottom()).toBe("88px");
    unmount();
    expect(toastBottom()).toBe("");
    expect(observers.every((o) => o.disconnected)).toBe(true);
  });

  it("follows the bar when it resizes", () => {
    const { getByTestId } = render(<Page state="approved" />);
    const bar = getByTestId("approved");
    setHeight(bar, 140);
    const live = observers.find((o) => !o.disconnected)!;
    act(() => live.callback([], live as unknown as ResizeObserver));
    expect(toastBottom()).toBe("156px");
  });

  it("moves to the new bar when the page switches bars, then clears when no bar is left", () => {
    const { rerender, getByTestId } = render(<Page state="approved" />);
    expect(toastBottom()).toBe("88px");

    rerender(<Page state="scheduled" />);
    expect(toastBottom()).toBe("136px");
    const live = observers.filter((o) => !o.disconnected);
    expect(live).toHaveLength(1);
    expect(live[0].targets).toEqual([getByTestId("scheduled")]);

    rerender(<Page state="none" />);
    expect(toastBottom()).toBe("");
    expect(observers.every((o) => o.disconnected)).toBe(true);
  });

  it("keeps the offset under Strict Mode", () => {
    render(
      <StrictMode>
        <Page state="approved" />
      </StrictMode>,
    );
    expect(toastBottom()).toBe("88px");
    expect(observers.filter((o) => !o.disconnected)).toHaveLength(1);
  });

  it("keeps the offset while two instances are mounted, whichever unmounts first", () => {
    const { rerender } = render(<TwoBars first second />);
    // The newest bar wins.
    expect(toastBottom()).toBe("136px");
    rerender(<TwoBars first={false} second />);
    expect(toastBottom()).toBe("136px");
    rerender(<TwoBars first={false} second={false} />);
    expect(toastBottom()).toBe("");

    rerender(<TwoBars first second />);
    expect(toastBottom()).toBe("136px");
    rerender(<TwoBars first second={false} />);
    // The remaining bar takes over.
    expect(toastBottom()).toBe("88px");
    rerender(<TwoBars first={false} second={false} />);
    expect(toastBottom()).toBe("");
  });

  it("keeps the new page's offset when its bar mounts before the old page cleans up", () => {
    const oldPage = render(<Page state="approved" />);
    expect(toastBottom()).toBe("88px");
    const newPage = render(<Page state="scheduled" />);
    expect(toastBottom()).toBe("136px");
    oldPage.unmount();
    expect(toastBottom()).toBe("136px");
    newPage.unmount();
    expect(toastBottom()).toBe("");
  });

  it("clears the offset after a Strict Mode bar unmounts", () => {
    const { unmount } = render(
      <StrictMode>
        <Page state="approved" />
      </StrictMode>,
    );
    expect(toastBottom()).toBe("88px");
    unmount();
    expect(toastBottom()).toBe("");
    expect(observers.every((o) => o.disconnected)).toBe(true);
  });

  it("works without ResizeObserver", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    const { unmount } = render(<Page state="approved" />);
    expect(toastBottom()).toBe("88px");
    unmount();
    expect(toastBottom()).toBe("");
  });
});
