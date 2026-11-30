import { describe, it, expect, vi, afterEach } from "vitest";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { renderHook, act } from "@testing-library/react";
import { useIsMobile, MOBILE_MEDIA_QUERY, getServerSnapshot } from "@/hooks/useIsMobile";

const originalMatchMedia = window.matchMedia;

function installMatchMedia(options: { legacy?: boolean } = {}) {
  let matches = false;
  const listeners: Array<() => void> = [];
  const mq: Record<string, unknown> = {
    get matches() {
      return matches;
    },
    media: MOBILE_MEDIA_QUERY,
    addListener: vi.fn((cb: () => void) => listeners.push(cb)),
    removeListener: vi.fn(),
  };
  if (!options.legacy) {
    mq.addEventListener = vi.fn((_: string, cb: () => void) => listeners.push(cb));
    mq.removeEventListener = vi.fn();
  }
  const matchMedia = vi.fn<(query: string) => typeof mq>(() => mq);
  window.matchMedia = matchMedia as unknown as typeof window.matchMedia;
  return {
    matchMedia,
    mq,
    set(value: boolean) {
      matches = value;
      listeners.forEach((cb) => cb());
    },
  };
}

afterEach(() => {
  window.matchMedia = originalMatchMedia;
});

describe("useIsMobile", () => {
  it("queries exactly (max-width: 767.98px)", () => {
    const { matchMedia } = installMatchMedia();
    renderHook(() => useIsMobile());
    expect(MOBILE_MEDIA_QUERY).toBe("(max-width: 767.98px)");
    expect(matchMedia).toHaveBeenCalled();
    for (const [query] of matchMedia.mock.calls) {
      expect(query).toBe("(max-width: 767.98px)");
    }
  });

  it("uses false as the server snapshot", () => {
    installMatchMedia().set(true);
    expect(getServerSnapshot()).toBe(false);
    function Probe() {
      return createElement("span", null, String(useIsMobile()));
    }
    expect(renderToString(createElement(Probe))).toContain("false");
  });

  it("updates when the registered change listener fires", () => {
    const media = installMatchMedia();
    const { result } = renderHook(() => useIsMobile());
    expect(result.current).toBe(false);
    act(() => media.set(true));
    expect(result.current).toBe(true);
    act(() => media.set(false));
    expect(result.current).toBe(false);
  });

  it("falls back to addListener when addEventListener is missing", () => {
    const media = installMatchMedia({ legacy: true });
    const { result, unmount } = renderHook(() => useIsMobile());
    expect(media.mq.addListener).toHaveBeenCalled();
    act(() => media.set(true));
    expect(result.current).toBe(true);
    unmount();
    expect(media.mq.removeListener).toHaveBeenCalled();
  });

  it("returns false when matchMedia is unavailable", () => {
    // @ts-expect-error simulate an environment without matchMedia
    window.matchMedia = undefined;
    const { result } = renderHook(() => useIsMobile());
    expect(result.current).toBe(false);
  });
});
