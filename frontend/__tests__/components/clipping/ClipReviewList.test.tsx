import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ClipReviewList } from "@/components/clipping/ClipReviewList";
import type { Clip } from "@/lib/clipping/clipsApi";

function clip(over: Partial<Clip>): Clip {
  return {
    id: "c",
    recording_id: "r1",
    status: "suggested",
    origin: "suggested",
    start_seconds: 10,
    end_seconds: 30,
    duration_seconds: 20,
    effective_duration_seconds: 20,
    removed_seconds: 0,
    title: "Clip",
    hook: null,
    score: 50,
    reason: null,
    keep_segments: null,
    pause_threshold: null,
    crop: null,
    captions: null,
    export_state: null,
    export_stale: false,
    export: null,
    video_media_item_id: null,
    campaign_id: null,
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-11-30T12:00:00Z",
    ...over,
  };
}

const CLIPS = [
  clip({ id: "a", title: "Suggested low", score: 40 }),
  clip({ id: "b", title: "Thrown away", status: "discarded", score: 99 }),
  clip({ id: "c", title: "Kept one", status: "accepted", score: 70 }),
  clip({ id: "d", title: "Suggested high", score: 90 }),
];

function setup(busyIds?: ReadonlySet<string>) {
  const handlers = { onSelect: vi.fn(), onAccept: vi.fn(), onDiscard: vi.fn(), onRestore: vi.fn() };
  render(<ClipReviewList clips={CLIPS} selectedId="d" busyIds={busyIds} {...handlers} />);
  return handlers;
}

describe("ClipReviewList", () => {
  it("groups Kept at the top, then To review, then Discarded, each with a heading and count", () => {
    setup();
    const list = screen.getByRole("list", { name: "Clips" });
    const headings = within(list).getAllByRole("heading", { level: 4 });
    expect(headings).toHaveLength(3);
    expect(headings[0]).toBe(within(list).getByRole("heading", { name: "Kept, 1 clip" }));
    expect(headings[1]).toBe(within(list).getByRole("heading", { name: "To review, 2 clips" }));
    expect(headings[2]).toBe(within(list).getByRole("heading", { name: "Discarded, 1 clip" }));
    const toReview = screen.getByRole("list", { name: "To review, 2 clips" });
    const titles = within(toReview)
      .getAllByRole("button")
      .filter((b) => b.hasAttribute("aria-pressed"))
      .map((b) => b.querySelector("span")?.textContent);
    expect(titles).toEqual(["Suggested high", "Suggested low"]);
  });

  it("shows a clip StatusBadge with the kit label", () => {
    setup();
    const kept = screen.getByRole("list", { name: "Kept, 1 clip" });
    expect(within(kept).getByText("Kept").closest("[data-family]")?.getAttribute("data-family")).toBe("waiting");
    const discarded = screen.getByRole("list", { name: "Discarded, 1 clip" });
    expect(within(discarded).getByText("Discarded").closest("[data-family]")?.getAttribute("data-family")).toBe("closed");
  });

  it("offers Keep and Discard to review, Discard when kept, Restore when discarded, and never Accept", () => {
    const h = setup();
    fireEvent.click(screen.getByRole("button", { name: "Keep Suggested high" }));
    expect(h.onAccept).toHaveBeenCalledWith(expect.objectContaining({ id: "d" }));
    expect(screen.queryByRole("button", { name: "Keep Kept one" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Discard Kept one" }));
    expect(h.onDiscard).toHaveBeenCalledWith(expect.objectContaining({ id: "c" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore Thrown away" }));
    expect(h.onRestore).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }));
    expect(screen.queryByText(/Accept/)).toBeNull();
  });

  it("marks the selected clip and keeps a busy clip's actions from firing twice", () => {
    const h = setup(new Set(["d", "b"]));
    expect(screen.getByRole("button", { pressed: true }).textContent).toMatch(/Suggested high/);
    fireEvent.click(screen.getByRole("button", { name: "Keep Suggested high" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore Thrown away" }));
    expect(h.onAccept).not.toHaveBeenCalled();
    expect(h.onRestore).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Keep Suggested high" })).toHaveAccessibleDescription(
      "Wait for this clip to save.",
    );
    expect(screen.getByRole("button", { name: "Restore Thrown away" })).toHaveAttribute("aria-busy", "true");
  });

  it("marks each row with its clip id", () => {
    setup();
    const row = document.querySelector('[data-clip-id="c"]')!;
    expect(row.tagName).toBe("LI");
    expect(within(row as HTMLElement).getByText("Kept one")).toBeTruthy();
  });

  it("shows the pressed action waiting and gives the other one a reason", () => {
    const handlers = { onSelect: vi.fn(), onAccept: vi.fn(), onDiscard: vi.fn(), onRestore: vi.fn() };
    const { rerender } = render(<ClipReviewList clips={CLIPS} selectedId={null} {...handlers} />);
    fireEvent.click(screen.getByRole("button", { name: "Discard Suggested high" }));
    rerender(<ClipReviewList clips={CLIPS} selectedId={null} busyIds={new Set(["d"])} {...handlers} />);
    expect(screen.getByRole("button", { name: "Discard Suggested high" })).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("button", { name: "Keep Suggested high" })).toHaveAccessibleDescription(
      "Wait for this clip to save.",
    );
  });

  it("keeps a clip with an unknown status in a fallback group", () => {
    const odd = clip({ id: "z", title: "From the future", status: "archived" as Clip["status"] });
    const handlers = { onSelect: vi.fn(), onAccept: vi.fn(), onDiscard: vi.fn(), onRestore: vi.fn() };
    render(<ClipReviewList clips={[...CLIPS, odd]} selectedId={null} {...handlers} />);
    const other = screen.getByRole("list", { name: "Other clips, 1 clip" });
    expect(within(other).getByText("From the future")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Other clips, 1 clip" })).toBeTruthy();
  });
});
