import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { StrictMode } from "react";
import { render, act, cleanup } from "@testing-library/react";
import { resetStickyFootersForTest, useStickyBar, useStickyFooter } from "@/hooks/useStickyFooter";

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

function stickyVar(name: "--sticky-top" | "--sticky-bottom"): string {
  return document.documentElement.style.getPropertyValue(name);
}

function TopBar({ height, hidden = false, testId }: { height: number; hidden?: boolean; testId?: string }) {
  const ref = useStickyBar("top");
  return (
    <div
      data-testid={testId}
      style={hidden ? { display: "none" } : undefined}
      ref={(el) => {
        if (el) setHeight(el, height);
        ref(el);
      }}
    />
  );
}

/** A controllable IntersectionObserver: each test says where a bar sits. */
const positions: {
  callback: IntersectionObserverCallback;
  options?: IntersectionObserverInit;
  target: Element | null;
  disconnected: boolean;
}[] = [];

class FakeIntersectionObserver {
  private entry: (typeof positions)[number];
  constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    this.entry = { callback, options, target: null, disconnected: false };
    positions.push(this.entry);
  }
  observe(target: Element) {
    this.entry.target = target;
  }
  unobserve() {}
  disconnect() {
    this.entry.disconnected = true;
  }
  takeRecords() {
    return [];
  }
}

/**
 * Reports a bar's box against the viewport shrunk by its edge line (top 57px,
 * as for a bar stuck under the 56px header plus the 1px probe).
 */
function report(target: Element, box: { top: number; bottom: number }, intersecting = true) {
  const observer = positions.find((p) => p.target === target && !p.disconnected)!;
  const record = {
    target,
    isIntersecting: intersecting,
    boundingClientRect: { top: box.top, bottom: box.bottom } as DOMRectReadOnly,
    rootBounds: { top: 57, bottom: 800 } as DOMRectReadOnly,
  } as IntersectionObserverEntry;
  act(() => observer.callback([record], observer as unknown as IntersectionObserver));
}

// s43, WCAG 2.4.11: the page's scroll padding reads one variable per edge.
describe("sticky edge variables", () => {
  beforeEach(() => {
    positions.length = 0;
  });

  it("a footer sets --sticky-bottom to its height and clears it on unmount", () => {
    const { unmount } = render(<Page state="approved" />);
    expect(stickyVar("--sticky-bottom")).toBe("72px");
    expect(stickyVar("--sticky-top")).toBe("");
    unmount();
    expect(stickyVar("--sticky-bottom")).toBe("");
  });

  it("sums every bar on the same edge, while the toast offset follows the newest", () => {
    const { rerender } = render(<TwoBars first second />);
    expect(stickyVar("--sticky-bottom")).toBe("192px");
    expect(toastBottom()).toBe("136px");
    rerender(<TwoBars first second={false} />);
    expect(stickyVar("--sticky-bottom")).toBe("72px");
  });

  it("sums two top bars", () => {
    render(
      <>
        <TopBar height={48} />
        <TopBar height={40} />
      </>,
    );
    expect(stickyVar("--sticky-top")).toBe("88px");
  });

  it("skips a hidden bar and a zero-height bar (md:hidden tabs on desktop)", () => {
    render(
      <>
        <TopBar height={48} hidden />
        <TopBar height={0} />
        <TopBar height={40} />
      </>,
    );
    expect(stickyVar("--sticky-top")).toBe("40px");
  });

  it("counts a bar again when it shows after a resize", () => {
    const { getByTestId } = render(<TopBar height={48} hidden testId="tabs" />);
    expect(stickyVar("--sticky-top")).toBe("");
    getByTestId("tabs").style.display = "";
    act(() => {
      window.dispatchEvent(new Event("resize"));
    });
    expect(stickyVar("--sticky-top")).toBe("48px");
  });

  it("a top bar counts only while it is stuck at its offset", () => {
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
    const { getByTestId } = render(<TopBar height={48} testId="tabs" />);
    const bar = getByTestId("tabs");
    // Probes the line 1px under its sticky offset (jsdom: top is auto, so 0).
    expect(positions[0].options?.rootMargin).toBe("-1px 0px 0px 0px");

    // Still in the page flow, below the edge: not stuck.
    report(bar, { top: 300, bottom: 348 });
    expect(stickyVar("--sticky-top")).toBe("");

    // Scrolled up to its offset: stuck.
    report(bar, { top: 56, bottom: 104 });
    expect(stickyVar("--sticky-top")).toBe("48px");

    // Scrolled off screen.
    report(bar, { top: -500, bottom: -452 }, false);
    expect(stickyVar("--sticky-top")).toBe("");
  });

  it("a bottom bar counts only while it sits on the bottom edge", () => {
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
    const { getByTestId } = render(<Page state="approved" />);
    const bar = getByTestId("approved");
    expect(positions[0].options?.rootMargin).toBe("0px 0px -1px 0px");
    // In the flow mid-page (a static bar on desktop).
    report(bar, { top: 400, bottom: 472 });
    expect(stickyVar("--sticky-bottom")).toBe("");
    // At the bottom edge.
    report(bar, { top: 728, bottom: 801 });
    expect(stickyVar("--sticky-bottom")).toBe("72px");
  });

  it("disconnects the position observer on unmount", () => {
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
    const { unmount } = render(<TopBar height={48} />);
    unmount();
    expect(positions.every((p) => p.disconnected)).toBe(true);
    expect(stickyVar("--sticky-top")).toBe("");
  });

  it("a top bar sets --sticky-top only, and leaves the toast offset alone", () => {
    const { unmount } = render(<TopBar height={48} />);
    expect(stickyVar("--sticky-top")).toBe("48px");
    expect(stickyVar("--sticky-bottom")).toBe("");
    expect(toastBottom()).toBe("");
    unmount();
    expect(stickyVar("--sticky-top")).toBe("");
  });

  it("marks each bar with data-sticky-bar for the scroll-margin rule, and unmarks it", () => {
    const { getByTestId, unmount } = render(<TopBar height={48} testId="tabs" />);
    const bar = getByTestId("tabs");
    expect(bar).toHaveAttribute("data-sticky-bar", "top");
    unmount();
    expect(bar).not.toHaveAttribute("data-sticky-bar");
  });

  it("keeps each edge's bars apart", () => {
    const top = render(<TopBar height={48} />);
    const bottom = render(<Page state="scheduled" />);
    top.unmount();
    expect(stickyVar("--sticky-top")).toBe("");
    expect(stickyVar("--sticky-bottom")).toBe("120px");
    bottom.unmount();
    expect(stickyVar("--sticky-bottom")).toBe("");
  });
});
