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
    PostCard: ({ campaign, onEdit }: { campaign: RoadmapCampaignSummary; onEdit: () => void }) => (
      <div data-testid={`card-${campaign.id}`}>
        <button type="button" onClick={onEdit}>
          Edit {campaign.id}
        </button>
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
    status: "pending",
    // Wednesday of the week starting Monday 2026-07-06.
    scheduled_for: "2026-07-08T10:00:00",
    ...overrides,
  };
}

function renderGrid(campaigns = [makeCampaign()]) {
  return render(
    <WeekGrid
      campaigns={campaigns}
      weekStartDate="2026-07-06"
      removedIds={new Set()}
      onRemove={vi.fn()}
      onUndo={vi.fn()}
      onUpdateCampaign={vi.fn()}
    />
  );
}

describe("WeekGrid", () => {
  beforeEach(() => {
    document.body.style.overflow = "";
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  describe("desktop (>= md)", () => {
    beforeEach(() => mockViewport(false));

    it("renders the 7-column scroller and no accordion", () => {
      const { container } = renderGrid();
      expect(screen.queryByTestId("week-accordion")).not.toBeInTheDocument();
      const grid = container.querySelector<HTMLElement>(".grid");
      expect(grid?.style.minWidth).toBe("1260px");
      expect(screen.queryAllByRole("button", { expanded: false })).toHaveLength(0);
    });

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

    it("re-expands the first day with posts when a different week is shown", () => {
      const props = {
        removedIds: new Set<string>(),
        onRemove: vi.fn(),
        onUndo: vi.fn(),
        onUpdateCampaign: vi.fn(),
      };
      const { rerender } = render(
        <WeekGrid campaigns={[makeCampaign()]} weekStartDate="2026-07-06" {...props} />
      );
      const wed = () => screen.getByRole("button", { name: /Wed Jul 8/i });
      expect(wed()).toHaveAttribute("aria-expanded", "true");
      fireEvent.click(wed());
      expect(wed()).toHaveAttribute("aria-expanded", "false");

      rerender(
        <WeekGrid
          campaigns={[makeCampaign({ id: "c2", scheduled_for: "2026-07-14T10:00:00" })]}
          weekStartDate="2026-07-13"
          {...props}
        />
      );
      expect(screen.getByRole("button", { name: /Tue Jul 14/i })).toHaveAttribute(
        "aria-expanded",
        "true"
      );
    });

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

    it("renders 7 day toggles with no 1260px scroller", () => {
      const { container } = renderGrid();
      expect(screen.getByTestId("week-accordion")).toBeInTheDocument();
      expect(container.querySelector('[style*="1260px"]')).toBeNull();
      const toggles = screen
        .getAllByRole("button")
        .filter((b) => b.hasAttribute("aria-expanded"));
      expect(toggles).toHaveLength(7);
      for (const t of toggles) {
        expect(t.className).toContain("min-h-[44px]");
        expect(t).toHaveAttribute("aria-controls");
      }
    });

    it("starts with the first day that has posts expanded", () => {
      renderGrid();
      const wed = screen.getByRole("button", { name: /Wed Jul 8/i });
      expect(wed).toHaveAttribute("aria-expanded", "true");
      expect(wed).toHaveTextContent("1 post");
      expect(screen.getByTestId("card-c1")).toBeInTheDocument();
      const mon = screen.getByRole("button", { name: /Mon Jul 6/i });
      expect(mon).toHaveAttribute("aria-expanded", "false");
      expect(mon).toHaveTextContent("0 posts");
    });

    it("toggles a day open and closed, showing the empty copy for a day with no posts", () => {
      renderGrid();
      const mon = screen.getByRole("button", { name: /Mon Jul 6/i });
      fireEvent.click(mon);
      expect(mon).toHaveAttribute("aria-expanded", "true");
      const panel = document.getElementById(mon.getAttribute("aria-controls")!)!;
      expect(within(panel).getByText("No posts this day")).toBeInTheDocument();
      fireEvent.click(mon);
      expect(mon).toHaveAttribute("aria-expanded", "false");
      expect(panel).toHaveAttribute("hidden");

      const wed = screen.getByRole("button", { name: /Wed Jul 8/i });
      fireEvent.click(wed);
      expect(wed).toHaveAttribute("aria-expanded", "false");
      expect(screen.queryByTestId("card-c1")).not.toBeInTheDocument();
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
