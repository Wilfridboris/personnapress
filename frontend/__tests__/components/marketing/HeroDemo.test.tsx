import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HeroDemo } from "@/components/marketing/home/HeroDemo";

const POSTER = "/images/landing/dashboard-overview.png";
const ALT = "PersonPress dashboard";
const SIZE = { posterWidth: 1637, posterHeight: 823 };

let reducedMotion = false;
let listeners: Array<() => void> = [];

function installMatchMedia({ legacy = false }: { legacy?: boolean } = {}) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => {
    const add = (_type: string | (() => void), cb?: () => void) =>
      listeners.push((typeof _type === "function" ? _type : cb) as () => void);
    const remove = (_type: string | (() => void), cb?: () => void) => {
      const fn = typeof _type === "function" ? _type : cb;
      listeners = listeners.filter((l) => l !== fn);
    };
    return {
      get matches() {
        return reducedMotion && query.includes("reduce");
      },
      media: query,
      ...(legacy
        ? { addListener: add, removeListener: remove }
        : { addEventListener: add, removeEventListener: remove }),
    };
  }) as unknown as typeof window.matchMedia;
}

function changeReducedMotion(reduce: boolean) {
  reducedMotion = reduce;
  act(() => {
    for (const l of [...listeners]) l();
  });
}

beforeEach(() => {
  reducedMotion = false;
  listeners = [];
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
});

afterEach(() => {
  vi.restoreAllMocks();
  // @ts-expect-error jsdom has no matchMedia; each test adds its own.
  delete window.matchMedia;
});

describe("HeroDemo", () => {
  it("renders the poster image at its own aspect ratio when there is no video", () => {
    const { container } = render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} />);
    const img = container.querySelector("img");
    expect(img).not.toBeNull();
    expect(img).toHaveAttribute("alt", ALT);
    expect(img).toHaveClass("object-contain");
    expect((img!.parentElement as HTMLElement).style.aspectRatio).toBe("1637 / 823");
    expect(container.querySelector("video")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("renders a muted, looping, inline autoplay video when given one", () => {
    installMatchMedia();
    const { container } = render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} videoSrc="/demo.mp4" />);
    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video).not.toBeNull();
    expect(video.muted).toBe(true);
    expect(video.loop).toBe(true);
    expect(video.autoplay).toBe(true);
    expect(video).toHaveAttribute("playsinline");
    expect(video).toHaveAttribute("src", "/demo.mp4");
    expect(video).toHaveAttribute("poster", POSTER);
    expect(video).toHaveAttribute("aria-label", ALT);
  });

  it("pauses and resumes the video from a visible toggle", () => {
    installMatchMedia();
    render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} videoSrc="/demo.mp4" />);
    fireEvent.click(screen.getByRole("button", { name: "Pause demo video" }));
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Play demo video" }));
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Pause demo video" })).toBeInTheDocument();
  });

  it("shows only the poster under reduced motion", () => {
    reducedMotion = true;
    installMatchMedia();
    const { container } = render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} videoSrc="/demo.mp4" />);
    expect(container.querySelector("video")).toBeNull();
    expect(container.querySelector("img")).toHaveAttribute("alt", ALT);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("swaps to the poster when reduced motion turns on after mount", () => {
    installMatchMedia();
    const { container } = render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} videoSrc="/demo.mp4" />);
    expect(container.querySelector("video")).not.toBeNull();
    changeReducedMotion(true);
    expect(container.querySelector("video")).toBeNull();
    expect(container.querySelector("img")).toHaveAttribute("alt", ALT);
  });

  it("listens with addListener where addEventListener is missing (old Safari)", () => {
    installMatchMedia({ legacy: true });
    const { container } = render(<HeroDemo posterSrc={POSTER} posterAlt={ALT} {...SIZE} videoSrc="/demo.mp4" />);
    expect(container.querySelector("video")).not.toBeNull();
    changeReducedMotion(true);
    expect(container.querySelector("video")).toBeNull();
  });
});
