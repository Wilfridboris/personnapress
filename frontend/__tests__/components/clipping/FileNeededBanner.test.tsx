import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FileNeededBanner } from "@/components/clipping/FileNeededBanner";
import { resetStickyFootersForTest } from "@/hooks/useStickyFooter";
import type { FileHandleStore, PickResult, ReopenResult } from "@/lib/clipping/fileHandles";

const FILE = new File(["x"], "talk.mp4");

function fakeHandle(name = "talk.mp4") {
  return { kind: "file", name, getFile: async () => FILE } as unknown as FileSystemFileHandle;
}

function store(over: Partial<FileHandleStore> = {}): FileHandleStore {
  return {
    canRemember: () => true,
    get: vi.fn(async () => null),
    remember: vi.fn(async () => undefined),
    forget: vi.fn(async () => undefined),
    reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "none" })),
    pick: vi.fn(async (): Promise<PickResult> => ({ status: "cancelled" })),
    ...over,
  };
}

/**
 * jsdom has no Tailwind: the banner is given its height, a stuck box at the
 * top edge, and the computed `position: sticky; top: 0px` the page CSS gives it.
 */
function stickBanner(px: number) {
  const isBanner = (el: Element) => el instanceof HTMLElement && el.hasAttribute("data-file-needed");
  const height = vi
    .spyOn(HTMLElement.prototype, "offsetHeight", "get")
    .mockImplementation(function (this: HTMLElement) {
      return isBanner(this) ? px : 0;
    });
  const rect = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const h = isBanner(this) ? px : 0;
    return { top: 0, left: 0, right: 800, bottom: h, width: 800, height: h, x: 0, y: 0, toJSON() {} } as DOMRect;
  });
  const realStyle = window.getComputedStyle.bind(window);
  const style = vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) => {
    const computed = realStyle(el, pseudo);
    if (!isBanner(el)) return computed;
    return new Proxy(computed, {
      get: (target, key) =>
        key === "position" ? "sticky" : key === "top" ? "0px" : Reflect.get(target, key as string),
    });
  });
  return () => {
    height.mockRestore();
    rect.mockRestore();
    style.mockRestore();
  };
}

describe("FileNeededBanner", () => {
  it("says the step needs the file and offers Reopen with the remembered name", async () => {
    const s = store({
      get: vi.fn(async () => fakeHandle("episode-12.mp4")),
      reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "opened", file: FILE, handle: fakeHandle() })),
    });
    const onFile = vi.fn(async () => true);
    render(<FileNeededBanner recordingId="r1" fileName="episode-12.mp4" onFile={onFile} store={s} />);
    expect(screen.getByText("This step needs the recording file.")).toBeTruthy();
    expect(screen.getByText(/It stays on this computer/)).toBeTruthy();
    const reopen = await screen.findByRole("button", { name: /Reopen episode-12\.mp4/ });
    fireEvent.click(reopen);
    await waitFor(() => expect(onFile).toHaveBeenCalledWith(FILE));
    expect(s.reopen).toHaveBeenCalledWith("r1");
    expect(s.forget).not.toHaveBeenCalled();
  });

  it("is sticky by default", () => {
    const { container } = render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={store()} />);
    expect(container.querySelector("[data-file-needed]")!.className).toMatch(/sticky/);
  });

  it("sticks below the mobile top bar and sets --sticky-top so focus is never under it (WCAG 2.4.11)", () => {
    const root = document.documentElement;
    const restore = stickBanner(88);
    try {
      const { container, unmount } = render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={store()} />);
      const banner = container.querySelector<HTMLElement>("[data-file-needed]")!;
      expect(banner.className).toContain("top-[var(--app-header-height)]");
      expect(banner.className).not.toMatch(/(^|\s)top-0(\s|$)/);
      expect(root.style.getPropertyValue("--sticky-top")).toBe("88px");
      unmount();
      expect(root.style.getPropertyValue("--sticky-top")).toBe("");
    } finally {
      restore();
      resetStickyFootersForTest();
    }
  });

  it("clears --sticky-top when it stops sticking while mounted", () => {
    const root = document.documentElement;
    // Only the banner has a height, and it sits stuck at the top edge.
    const restore = stickBanner(64);
    try {
      const s = store();
      const { rerender, unmount } = render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={s} />);
      expect(root.style.getPropertyValue("--sticky-top")).toBe("64px");
      rerender(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={s} sticky={false} />);
      expect(root.style.getPropertyValue("--sticky-top")).toBe("");
      unmount();
    } finally {
      restore();
    }
  });

  it("sets no sticky offset when it does not stick", () => {
    const { container } = render(
      <FileNeededBanner recordingId="r1" onFile={vi.fn()} store={store()} sticky={false} />,
    );
    expect(container.querySelector("[data-file-needed]")!.className).not.toMatch(/sticky/);
    expect(document.documentElement.style.getPropertyValue("--sticky-top")).toBe("");
  });

  it("falls back to the picker when permission is denied", async () => {
    const s = store({
      get: vi.fn(async () => fakeHandle()),
      reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "denied" })),
    });
    const onFile = vi.fn();
    render(<FileNeededBanner recordingId="r1" onFile={onFile} store={s} />);
    fireEvent.click(await screen.findByRole("button", { name: /Reopen talk\.mp4/ }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe("Reading the file was not allowed. Choose the file instead."),
    );
    expect(onFile).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Choose another file" })).toBeTruthy();
  });

  it("forgets a reopened file that does not match and shows the caller's message", async () => {
    const s = store({
      get: vi.fn(async () => fakeHandle()),
      reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "opened", file: FILE, handle: fakeHandle() })),
    });
    const { rerender } = render(<FileNeededBanner recordingId="r1" onFile={async () => false} store={s} />);
    fireEvent.click(await screen.findByRole("button", { name: /Reopen talk\.mp4/ }));
    await waitFor(() => expect(s.forget).toHaveBeenCalledWith("r1"));
    expect(await screen.findByRole("button", { name: "Choose the file" })).toBeTruthy();
    const mismatch = "The file details do not match. Select the file again.";
    rerender(<FileNeededBanner recordingId="r1" onFile={async () => false} store={s} error={mismatch} />);
    expect(screen.getByRole("alert").textContent).toBe(mismatch);
  });

  it("picks with a handle and remembers it only when the file matches", async () => {
    const handle = fakeHandle("talk.mp4");
    const s = store({ pick: vi.fn(async (): Promise<PickResult> => ({ status: "picked", file: FILE, handle })) });
    const onFile = vi.fn(async () => true);
    render(<FileNeededBanner recordingId="r1" onFile={onFile} store={s} />);
    fireEvent.click(screen.getByRole("button", { name: "Choose the file" }));
    await waitFor(() => expect(s.remember).toHaveBeenCalledWith("r1", handle));
    expect(onFile).toHaveBeenCalledWith(FILE);
    expect(await screen.findByRole("button", { name: /Reopen talk\.mp4/ })).toBeTruthy();
  });

  it("does not remember a picked file that does not match", async () => {
    const s = store({
      pick: vi.fn(async (): Promise<PickResult> => ({ status: "picked", file: FILE, handle: fakeHandle() })),
    });
    render(<FileNeededBanner recordingId="r1" onFile={async () => false} store={s} />);
    fireEvent.click(screen.getByRole("button", { name: "Choose the file" }));
    await waitFor(() => expect(s.pick).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Choose the file" })).not.toHaveAttribute("aria-busy"));
    expect(s.remember).not.toHaveBeenCalled();
  });

  it("uses a plain file input where handles are not available", async () => {
    const s = store({ canRemember: () => false });
    const onFile = vi.fn();
    const { container } = render(<FileNeededBanner recordingId="r1" onFile={onFile} store={s} />);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const click = vi.spyOn(input, "click");
    fireEvent.click(screen.getByRole("button", { name: "Choose the file" }));
    expect(click).toHaveBeenCalled();
    expect(s.pick).not.toHaveBeenCalled();
    expect(s.get).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { files: [FILE] } });
    expect(onFile).toHaveBeenCalledWith(FILE);
  });

  it("shows the reason when the file cannot be chosen yet", () => {
    render(
      <FileNeededBanner
        recordingId="r1"
        onFile={vi.fn()}
        store={store()}
        disabledReason="The recording details are loading."
      />,
    );
    const choose = screen.getByRole("button", { name: "Choose the file" });
    expect(choose).toHaveAttribute("aria-disabled", "true");
    expect(choose).toHaveAccessibleDescription("The recording details are loading.");
  });

  it("announces while the caller checks the file and says why the buttons wait", () => {
    render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={store()} checking />);
    expect(screen.getByRole("status").textContent).toBe("Checking the file.");
    const choose = screen.getByRole("button", { name: "Choose the file" });
    expect(choose).toHaveAttribute("aria-busy", "true");
    expect(choose).toHaveAccessibleDescription("Wait while the file is checked.");
  });

  it("says Choose the file and drops the Reopen button when nothing is remembered any more", async () => {
    const s = store({
      get: vi.fn(async () => fakeHandle()),
      reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "none" })),
    });
    render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={s} />);
    fireEvent.click(await screen.findByRole("button", { name: /Reopen talk\.mp4/ }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Choose the file."));
    expect(screen.queryByRole("button", { name: /Reopen/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Choose the file" })).toBeTruthy();
  });

  it("says the remembered file is gone and offers the picker", async () => {
    const s = store({
      get: vi.fn(async () => fakeHandle()),
      reopen: vi.fn(async (): Promise<ReopenResult> => ({ status: "gone" })),
    });
    render(<FileNeededBanner recordingId="r1" onFile={vi.fn()} store={s} />);
    fireEvent.click(await screen.findByRole("button", { name: /Reopen talk\.mp4/ }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe("The file could not be found where it was. Choose the file."),
    );
    expect(screen.queryByRole("button", { name: /Reopen/ })).toBeNull();
  });

  it("never opens the input after an await; the next click uses the plain input", async () => {
    const s = store({ pick: vi.fn(async (): Promise<PickResult> => ({ status: "unsupported" })) });
    const onFile = vi.fn();
    const { container } = render(<FileNeededBanner recordingId="r1" onFile={onFile} store={s} />);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const click = vi.spyOn(input, "click");
    fireEvent.click(screen.getByRole("button", { name: "Choose the file" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Choose the file again."));
    expect(click).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Choose the file" })).not.toHaveAttribute("aria-busy"));
    fireEvent.click(screen.getByRole("button", { name: "Choose the file" }));
    expect(click).toHaveBeenCalledTimes(1);
    expect(s.pick).toHaveBeenCalledTimes(1);
  });
});
