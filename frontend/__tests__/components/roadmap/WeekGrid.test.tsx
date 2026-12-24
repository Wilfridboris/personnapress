// Fixed zone so the local day of each post is known.
process.env.TZ = "UTC";

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import type { RoadmapCampaignSummary } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-abc" }),
}));

vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn() },
  APIError: class APIError extends Error {},
}));

// Keep the real getPlatformInfo; replace the card with a minimal edit trigger.
vi.mock("@/components/roadmap/PostCard", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/roadmap/PostCard")>();
  return {
    ...actual,
    PostCard: ({
      campaign,
      onEdit,
      onRemove,
      onRestore,
    }: {
      campaign: RoadmapCampaignSummary;
      onEdit: () => void;
      onRemove?: (fromKeyboard: boolean) => void;
      onRestore?: () => void;
    }) => (
      <div data-testid={`card-${campaign.id}`}>
        <button type="button" onClick={onEdit}>
          Edit {campaign.id}
        </button>
        {onRemove && (
          <button type="button" onClick={() => onRemove(false)}>
            Remove {campaign.id}
          </button>
        )}
        {onRestore && (
          <button type="button" onClick={onRestore}>
            Restore {campaign.id}
          </button>
        )}
      </div>
    ),
  };
});

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { WeekGrid, editorTitle } from "@/components/roadmap/WeekGrid";

const weekGridSource = readFileSync(resolve(__dirname, "../../../components/roadmap/WeekGrid.tsx"), "utf8");
// A fixed pixel or rem width (w-[208px], min-w-[30rem]) can outgrow the column.
const FIXED_WIDTH = /(^|\s|:)(min-)?w-\[\d+(\.\d+)?(px|rem)\]/;

const originalMatchMedia = window.matchMedia;

function mockViewport(mobile: boolean) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: mobile && query.includes("max-width"),
    media: query,
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

function makeCampaign(overrides: Partial<RoadmapCampaignSummary> = {}): RoadmapCampaignSummary {
  return {
    id: "c1",
    campaign_type: "social",
    platform_hint: "x",
    x_post: "Hello world",
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "pending_approval",
    schedulable: true,
    // Wednesday of the week starting Monday 2026-07-06.
    scheduled_for: "2026-07-08T10:00:00",
    ...overrides,
  };
}

function renderGrid(
  campaigns = [makeCampaign()],
  handlers: { onRemove?: (id: string, fromKeyboard: boolean) => void; onRestore?: (id: string) => void } = {
    onRemove: vi.fn(),
    onRestore: vi.fn(),
  }
) {
  return render(
    <WeekGrid
      campaigns={campaigns}
      weekStartDate="2026-07-06"
      onRemove={handlers.onRemove}
      onRestore={handlers.onRestore}
      onUpdateCampaign={vi.fn()}
    />
  );
}

function rowLabels(): string[] {
  return screen.getAllByTestId("day-row").map((row) => within(row).getByRole("heading").textContent ?? "");
}

function row(label: string): HTMLElement {
  return screen.getByRole("region", { name: label });
}

describe("WeekGrid", () => {
  beforeEach(() => {
    document.body.style.overflow = "";
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  describe("day rows", () => {
    beforeEach(() => mockViewport(false));

    it("shows one row per day, Monday to Sunday, with the post on its local day", () => {
      renderGrid();
      expect(rowLabels()).toEqual([
        "Mon 6 Jul",
        "Tue 7 Jul",
        "Wed 8 Jul",
        "Thu 9 Jul",
        "Fri 10 Jul",
        "Sat 11 Jul",
        "Sun 12 Jul",
      ]);
      expect(within(row("Wed 8 Jul")).getByTestId("card-c1")).toBeInTheDocument();
      expect(within(row("Mon 6 Jul")).getByText("No posts.")).toBeInTheDocument();
      expect(screen.queryByText("Not scheduled")).not.toBeInTheDocument();
    });

    it("adds a dated row after Sunday for a slot on the next Monday", () => {
      renderGrid([makeCampaign(), makeCampaign({ id: "c2", scheduled_for: "2026-07-13T09:00:00" })]);
      expect(rowLabels()).toHaveLength(8);
      expect(rowLabels()[7]).toBe("Mon 13 Jul");
      expect(within(row("Mon 13 Jul")).getByTestId("card-c2")).toBeInTheDocument();
    });

    it("groups waiting posts with no time under Not scheduled, never on an invented day", () => {
      renderGrid([makeCampaign({ scheduled_for: null })]);
      const group = row("Not scheduled");
      expect(within(group).getByTestId("card-c1")).toBeInTheDocument();
      expect(within(group).getByText("Connect an account or blog to schedule these.")).toBeInTheDocument();
      for (const label of rowLabels().slice(0, 7)) {
        expect(within(row(label)).queryByTestId("card-c1")).not.toBeInTheDocument();
      }
    });

    it("lists removed posts under Not included (N) with Restore", () => {
      const onRestore = vi.fn();
      renderGrid([makeCampaign(), makeCampaign({ id: "c2", status: "rejected" })], {
        onRemove: vi.fn(),
        onRestore,
      });
      const group = row("Not included (1)");
      expect(within(group).getByTestId("card-c2")).toBeInTheDocument();
      expect(within(group).queryByRole("button", { name: "Remove c2" })).not.toBeInTheDocument();
      fireEvent.click(within(group).getByRole("button", { name: "Restore c2" }));
      expect(onRestore).toHaveBeenCalledWith("c2");
    });

    it("offers Remove only on pending posts of a ready plan", () => {
      const onRemove = vi.fn();
      renderGrid(
        [
          makeCampaign(),
          makeCampaign({ id: "pub", status: "published" }),
          makeCampaign({ id: "bad", status: "failed" }),
        ],
        { onRemove, onRestore: vi.fn() }
      );
      fireEvent.click(screen.getByRole("button", { name: "Remove c1" }));
      expect(onRemove).toHaveBeenCalledWith("c1", false);
      expect(screen.queryByRole("button", { name: "Remove pub" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Remove bad" })).not.toBeInTheDocument();
    });

    it("offers no Remove or Restore on an approved plan", () => {
      renderGrid([makeCampaign(), makeCampaign({ id: "c2", status: "rejected" })], {});
      expect(screen.queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Restore/ })).not.toBeInTheDocument();
    });

    it("lays the posts of a day out in a responsive grid of cards that fill their column", () => {
      const { container } = renderGrid([
        makeCampaign(),
        makeCampaign({ id: "c2" }),
        makeCampaign({ id: "c3" }),
        makeCampaign({ id: "c4" }),
        makeCampaign({ id: "c5" }),
      ]);
      const wed = row("Wed 8 Jul");
      const grid = within(wed).getByTestId("day-grid");
      expect(grid.className).toContain("grid-cols-1");
      expect(grid.className).toContain("sm:grid-cols-2");
      expect(grid.className).toContain("xl:grid-cols-3");
      expect(grid.querySelectorAll("li")).toHaveLength(5);
      // The day label sits above the posts below lg, beside them from lg.
      expect(wed.className).toContain("flex-col");
      expect(wed.className).toContain("lg:flex-row");
      expect(screen.queryByTestId("day-list")).not.toBeInTheDocument();
      // Nothing can push the page wider than the content area.
      expect(container.querySelector('[style*="width"]')).toBeNull();
      expect(container.querySelector(".overflow-x-auto")).toBeNull();
      for (const el of container.querySelectorAll<HTMLElement>("[class]")) {
        expect(el.className).not.toMatch(FIXED_WIDTH);
      }
    });

    it("sets no fixed width wider than its container anywhere in its source", () => {
      expect(weekGridSource).not.toMatch(FIXED_WIDTH);
      expect(weekGridSource).not.toContain("w-[208px]");
    });
  });

  describe("narrow screens (< sm)", () => {
    beforeEach(() => mockViewport(true));

    it("renders a plain list per day", () => {
      renderGrid([makeCampaign(), makeCampaign({ id: "c2" })]);
      const list = within(row("Wed 8 Jul")).getByTestId("day-list");
      expect(list.tagName).toBe("UL");
      expect(list.className).toContain("flex-col");
      expect(list.className).not.toContain("grid");
      expect(within(list).getAllByRole("listitem")).toHaveLength(2);
      expect(screen.queryByTestId("day-grid")).not.toBeInTheDocument();
    });
  });

  describe("editor sheet", () => {
    beforeEach(() => mockViewport(false));

    it("opens the kit Dialog sheet titled by the platform; Esc closes it and focus returns", async () => {
      renderGrid();
      const trigger = screen.getByRole("button", { name: "Edit c1" });
      trigger.focus();
      fireEvent.click(trigger);

      const dialog = screen.getByRole("dialog", { name: "Edit X post" });
      expect(dialog).toHaveAttribute("aria-modal", "true");
      expect(within(dialog).getByRole("heading", { level: 2, name: "Edit X post" })).toBeInTheDocument();
      const panel = dialog.querySelector<HTMLElement>("[data-dialog-panel]")!;
      // Sheet variant: full height on the right, full screen below md.
      expect(panel.className).toContain("h-full");
      expect(panel.className).toContain("max-md:inset-0");
      expect(document.body.style.overflow).toBe("hidden");
      expect(within(dialog).getByRole("button", { name: "Close dialog" })).toHaveFocus();

      fireEvent.keyDown(document, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(document.body.style.overflow).toBe("");
      expect(trigger).toHaveFocus();
    });

    it("titles a published post without Edit and shows Close", () => {
      renderGrid([makeCampaign({ status: "published" })]);
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      const dialog = screen.getByRole("dialog", { name: "X post" });
      const bar = dialog.querySelector<HTMLElement>("[data-post-edit-actions]")!;
      expect(within(bar).getByRole("button", { name: "Close" })).toBeInTheDocument();
    });

    it("closes from the close button and returns focus to the card", async () => {
      renderGrid();
      const trigger = screen.getByRole("button", { name: "Edit c1" });
      trigger.focus();
      fireEvent.click(trigger);
      fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(trigger).toHaveFocus();
    });

    it("keeps Tab inside the editor", () => {
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      const dialog = screen.getByRole("dialog");
      const cancel = within(dialog).getByRole("button", { name: "Cancel" });
      cancel.focus();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(within(dialog).getByRole("button", { name: "Close dialog" })).toHaveFocus();
    });

    it("ignores an Escape typed during IME composition", () => {
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      fireEvent.keyDown(document, { key: "Escape", isComposing: true });
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("reads the open post from the live plan and closes when it leaves", () => {
      const { rerender } = renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      expect(screen.getByRole("dialog", { name: "Edit X post" })).toBeInTheDocument();
      const props = { weekStartDate: "2026-07-06", onUpdateCampaign: vi.fn() };
      rerender(<WeekGrid campaigns={[makeCampaign({ status: "published" })]} {...props} />);
      expect(screen.getByRole("dialog", { name: "X post" })).toBeInTheDocument();
      rerender(<WeekGrid campaigns={[]} {...props} />);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      rerender(<WeekGrid campaigns={[makeCampaign()]} {...props} />);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("ignores Escape, the backdrop and the close button while a save is in flight", async () => {
      const { campaignsApi } = await import("@/lib/api");
      vi.mocked(campaignsApi.patch).mockReturnValue(new Promise(() => {}));
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));
      await waitFor(() => expect(screen.getByRole("button", { name: /Saving/i })).toBeInTheDocument());
      fireEvent.keyDown(document, { key: "Escape" });
      fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
  });

  describe("mobile (< md)", () => {
    beforeEach(() => mockViewport(true));

    it("keeps the Save and Cancel bar sticky with 44px targets", () => {
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      const dialog = screen.getByRole("dialog", { name: "Edit X post" });
      const close = within(dialog).getByRole("button", { name: "Close dialog" });
      expect(close.className).toContain("max-md:min-h-[44px]");
      expect(close.className).toContain("max-md:min-w-[44px]");

      const bar = dialog.querySelector<HTMLElement>("[data-post-edit-actions]")!;
      expect(bar.className).toContain("max-md:sticky");
      // On the edge of the Dialog panel (p-6), not 1.5rem above it.
      expect(dialog.querySelector("[data-dialog-panel]")).toHaveClass("p-6");
      expect(bar).toHaveClass("max-md:bottom-[calc(var(--kb-offset,0px)-1.5rem)]", "max-md:-mb-6");
      expect(bar.className).toContain("env(safe-area-inset-bottom)");
      const save = within(bar).getByRole("button", { name: "Save changes" });
      const cancel = within(bar).getByRole("button", { name: "Cancel" });
      expect(save.className).toContain("max-md:flex-1");
      expect(cancel.className).toContain("max-md:min-h-[44px]");
      expect(within(dialog).getByRole("textbox").className).toContain("max-md:text-base");
    });
  });
});

describe("editorTitle", () => {
  it("names the platform, without Edit once published", () => {
    expect(editorTitle(makeCampaign({ platform_hint: "linkedin", linkedin_post: "Hi" }))).toBe("Edit LinkedIn post");
    expect(editorTitle(makeCampaign({ platform_hint: "instagram", status: "published" }))).toBe("Instagram post");
  });
});
