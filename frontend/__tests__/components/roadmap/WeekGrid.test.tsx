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

import { WeekGrid } from "@/components/roadmap/WeekGrid";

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

function setViewport(width: number) {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: width });
  window.dispatchEvent(new Event("resize"));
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

    it("lists removed posts under Removed (N) with Restore", () => {
      const onRestore = vi.fn();
      renderGrid([makeCampaign(), makeCampaign({ id: "c2", status: "rejected" })], {
        onRemove: vi.fn(),
        onRestore,
      });
      const group = row("Removed (1)");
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

    it.each([375, 1280])("at %ipx lays out wrapping rows with no fixed width or scroller", (width) => {
      setViewport(width);
      const { container } = renderGrid([
        makeCampaign(),
        makeCampaign({ id: "c2" }),
        makeCampaign({ id: "c3" }),
        makeCampaign({ id: "c4" }),
        makeCampaign({ id: "c5" }),
      ]);
      expect(container.querySelector('[style*="min-width"]')).toBeNull();
      expect(container.querySelector(".overflow-x-auto")).toBeNull();
      // Cards wrap inside each row; below 640px the label stacks above them.
      const wed = row("Wed 8 Jul");
      expect(wed.className).toContain("max-sm:flex-col");
      expect(wed.querySelector("ul")?.className).toContain("flex-wrap");
      expect(wed.querySelectorAll("li")).toHaveLength(5);
    });
  });

  describe("desktop (>= md)", () => {
    beforeEach(() => mockViewport(false));

    it("opens the editor drawer as a labelled dialog without locking scroll; Esc closes it", async () => {
      renderGrid();
      const trigger = screen.getByRole("button", { name: "Edit c1" });
      trigger.focus();
      fireEvent.click(trigger);

      const dialog = screen.getByRole("dialog", { name: /Editing X post/i });
      expect(dialog).toHaveAttribute("aria-modal", "true");
      expect(dialog.className).toContain("w-[480px]");
      expect(document.body.style.overflow).toBe("");
      expect(screen.getByRole("button", { name: "Close editor" })).toHaveFocus();

      fireEvent.keyDown(document, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(trigger).toHaveFocus();
    });
  });

  describe("mobile (< md)", () => {
    beforeEach(() => mockViewport(true));

    it("ignores Escape while a save is in flight", async () => {
      const { campaignsApi } = await import("@/lib/api");
      vi.mocked(campaignsApi.patch).mockReturnValue(new Promise(() => {}));
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));
      await waitFor(() =>
        expect(screen.getByRole("button", { name: /Saving/i })).toBeInTheDocument()
      );
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });

    it("opens a full-screen editor with a 44px close and a Save/Cancel bar, locks scroll, Esc restores focus", async () => {
      renderGrid();
      const trigger = screen.getByRole("button", { name: "Edit c1" });
      trigger.focus();
      fireEvent.click(trigger);

      const dialog = screen.getByRole("dialog", { name: /Editing X post/i });
      expect(dialog.className).toContain("max-md:inset-0");
      expect(dialog.className).toContain("max-md:z-[60]");
      expect(dialog.className).toContain("max-md:bg-[#FFFFFF]");
      expect(document.body.style.overflow).toBe("hidden");

      const close = within(dialog).getByRole("button", { name: "Close editor" });
      expect(close.className).toContain("max-md:min-h-[44px]");
      expect(close.className).toContain("max-md:min-w-[44px]");

      const bar = dialog.querySelector<HTMLElement>("[data-post-edit-actions]")!;
      expect(bar.className).toContain("max-md:sticky");
      expect(bar.className).toContain("max-md:bottom-[var(--kb-offset,0px)]");
      expect(bar.className).toContain("env(safe-area-inset-bottom)");
      const save = within(bar).getByRole("button", { name: "Save changes" });
      const cancel = within(bar).getByRole("button", { name: "Cancel" });
      expect(save.className).toContain("max-md:flex-1");
      expect(cancel.className).toContain("max-md:min-h-[44px]");
      expect(within(dialog).getByRole("textbox").className).toContain("max-md:text-base");

      fireEvent.keyDown(document, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(document.body.style.overflow).toBe("");
      expect(trigger).toHaveFocus();
    });

    it("keeps Tab inside the editor", () => {
      renderGrid();
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      const dialog = screen.getByRole("dialog");
      const cancel = within(dialog).getByRole("button", { name: "Cancel" });
      cancel.focus();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(within(dialog).getByRole("button", { name: "Close editor" })).toHaveFocus();
    });

    it("shows Close for a published post in the sticky bar", () => {
      renderGrid([makeCampaign({ status: "published" })]);
      fireEvent.click(screen.getByRole("button", { name: "Edit c1" }));
      const dialog = screen.getByRole("dialog", { name: /Published X post/i });
      const bar = dialog.querySelector<HTMLElement>("[data-post-edit-actions]")!;
      expect(within(bar).getByRole("button", { name: "Close" })).toBeInTheDocument();
    });
  });
});
