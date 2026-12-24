/** "Upload content" brings the Content files panel into view and opens the picker. */
import { describe, it, expect, vi } from "vitest";
import { createRef } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { FileUploadPanel, type FileUploadPanelHandle } from "@/components/clients/FileUploadPanel";

vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({ data: { files: [], total: 0 }, isLoading: false }),
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({ filesApi: { list: vi.fn() }, clientsApi: {} }));

describe("FileUploadPanel triggerFileInput", () => {
  it("scrolls the panel into view, focuses it, then opens the file picker", () => {
    const ref = createRef<FileUploadPanelHandle>();
    const { container } = render(<FileUploadPanel ref={ref} clientId="client-abc" />);
    const section = screen.getByRole("region", { name: "Content files" });
    const calls: string[] = [];
    section.scrollIntoView = vi.fn(() => void calls.push("scroll"));
    const focus = section.focus.bind(section);
    section.focus = vi.fn((opts?: FocusOptions) => {
      calls.push("focus");
      focus(opts);
    });
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    input.click = vi.fn(() => void calls.push("click"));
    ref.current?.triggerFileInput();
    expect(section.scrollIntoView).toHaveBeenCalledWith({ block: "start" });
    expect(section.focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(calls).toEqual(["scroll", "focus", "click"]);
    expect(document.activeElement).toBe(section);
    expect(section).toHaveAttribute("tabindex", "-1");
  });
});

describe("FileUploadPanel hidden file input", () => {
  it("keeps the aria-hidden file input out of the tab order (axe aria-hidden-focus)", async () => {
    const { expectNoSeriousViolations } = await import("../../a11y/axe");
    const { container } = render(<FileUploadPanel clientId="client-abc" />);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input).toHaveAttribute("aria-hidden", "true");
    expect(input).toHaveAttribute("tabindex", "-1");
    await expectNoSeriousViolations(container);
  }, 20_000);
});

describe("FileUploadPanel refused upload", () => {
  it("shows the server's reason when the refused name comes back cleaned", async () => {
    const reason = "This file name contains a hidden character. Rename the file and try again.";
    class FakeXhr {
      upload = {};
      status = 200;
      responseText = JSON.stringify({ uploaded: [], errors: [{ filename: "ab.txt", error: reason }] });
      onload: () => void = () => undefined;
      open() {}
      send() {
        this.onload();
      }
    }
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    try {
      const { container } = render(<FileUploadPanel clientId="client-abc" />);
      const input = container.querySelector('input[type="file"]') as HTMLInputElement;
      fireEvent.change(input, { target: { files: [new File(["x"], "a\u200bb.txt", { type: "text/plain" })] } });
      expect(await screen.findByText(reason)).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
