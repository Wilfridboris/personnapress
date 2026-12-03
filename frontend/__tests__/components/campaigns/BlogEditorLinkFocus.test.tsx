import { describe, it, expect, vi, beforeAll } from "vitest";
import { render, screen, fireEvent, within, act, waitFor } from "@testing-library/react";
import { BlogEditor } from "@/components/campaigns/BlogEditor";

// Real TipTap (unlike BlogEditor.test.tsx, which mocks it) so the editor can
// take focus back after the link dialog closes (Kit 4.4 focus return: the
// dialog must not steal focus from where the confirm handler put it).

vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  imagesApi: { upload: vi.fn() },
}));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: () => void }) => unknown) => selector({ addToast: vi.fn() }),
}));

// ProseMirror scrolls the selection into view on focus; jsdom has no layout.
beforeAll(() => {
  const emptyRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: [][Symbol.iterator] }) as unknown as DOMRectList;
  const zeroRect = () => new DOMRect(0, 0, 0, 0);
  for (const proto of [Range.prototype, Element.prototype, Text.prototype] as unknown as Array<Record<string, unknown>>) {
    if (typeof proto.getClientRects !== "function") proto.getClientRects = emptyRects;
    if (typeof proto.getBoundingClientRect !== "function") proto.getBoundingClientRect = zeroRect;
  }
});

describe("BlogEditor link dialog focus (Kit 4.4)", () => {
  it("leaves focus in the editor after inserting a link", async () => {
    const { container } = render(
      <BlogEditor initialHtml="<p>Hello world</p>" campaignId="camp-1" clientId="client-1" />
    );
    await waitFor(() => expect(container.querySelector(".ProseMirror")).not.toBeNull());

    const trigger = screen.getByRole("button", { name: "Insert or edit link" });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("URL"), { target: { value: "https://example.com" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Insert link" }));

    // TipTap's focus command runs in a requestAnimationFrame.
    await act(async () => {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(undefined)));
    });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(container.querySelector(".ProseMirror")).toHaveFocus();
  });
});
