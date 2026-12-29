import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, resolve } from "path";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  resetStickyFootersForTest,
  STICKY_EDGE_VARS,
} from "@/hooks/useStickyFooter";

// Batch 15 (s43), WCAG 2.4.11 Focus not obscured: the page's scroll padding
// reads one variable per page edge, and each of implementer A's sticky bars
// sets its variable while it is on screen. (The Plan My Week and Clips bars
// have their own tests next to their components.)

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/campaigns/campaign-123",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({
      addToast: vi.fn(),
      settleToasts: vi.fn(),
      showUpgradePrompt: vi.fn(),
      openMobileDrawer: vi.fn(),
      openCreateDialog: vi.fn(),
      isMobileDrawerOpen: false,
    }),
}));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => undefined,
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { getPostFormats: vi.fn().mockResolvedValue({ posts: [] }) },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  jobsApi: { get: vi.fn() },
  APIError: class APIError extends Error {},
}));
// Stands in for the editor: only its toolbar matters here.
vi.mock("@/components/campaigns/BlogEditor", () => ({
  BlogEditor: () => (
    <div data-editor-toolbar="" role="toolbar" aria-label="Text formatting" />
  ),
}));
vi.mock("@/components/campaigns/SocialPostEditors", () => ({
  SocialPostEditors: () => null,
}));
vi.mock("@/components/campaigns/MediaTray", () => ({ MediaTray: () => null }));
vi.mock("@/app/(app)/campaigns/[id]/approval-panel", () => ({
  ApprovalPanel: () => null,
}));

import { PublishBar } from "@/components/campaigns/PublishBar";
import { ApprovalGateClient } from "@/app/(app)/campaigns/[id]/ApprovalGateClient";
import { MobileTopBar } from "@/components/layout/MobileTopBar";
import { MAIN_CONTENT_ID } from "@/components/layout/AppShell";
import { Dialog, MODAL_ACTIONS_HEIGHT_VAR } from "@/components/ui/Dialog";
import type { Campaign } from "@/lib/types";

// Resolved from this file, not the working directory. (jsdom's URL cannot
// resolve against a file: URL, so the path is joined by hand.)
const css = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../../app/globals.css"), "utf8");

interface CssRule {
  /** Enclosing at-rule preludes, outermost first ("@media (width < 48rem)"). */
  at: string[];
  selector: string;
  /** Declarations, with whitespace removed from each value. */
  decls: Record<string, string>;
}

/** Whitespace- and comment-tolerant reading of globals.css: every style rule. */
function parseCss(source: string): CssRule[] {
  const text = source.replace(/\/\*[\s\S]*?\*\//g, "");
  const rules: CssRule[] = [];
  const stack: string[] = [];
  let buffer = "";
  for (const ch of text) {
    if (ch === "{") {
      stack.push(buffer.replace(/\s+/g, " ").trim());
      buffer = "";
    } else if (ch === "}") {
      const prelude = stack.pop() ?? "";
      if (!prelude.startsWith("@")) {
        const decls: Record<string, string> = {};
        for (const part of buffer.split(";")) {
          const i = part.indexOf(":");
          if (i > 0)
            decls[part.slice(0, i).trim()] = part
              .slice(i + 1)
              .replace(/\s+/g, "");
        }
        rules.push({
          at: stack.filter((p) => p.startsWith("@")),
          selector: prelude,
          decls,
        });
      }
      buffer = "";
    } else {
      buffer += ch;
    }
  }
  return rules;
}

const rules = parseCss(css);
const squash = (value: string) => value.replace(/\s+/g, "");

/** Declarations of the rules for `selector` (compared without whitespace), outside or inside `at`. */
function decls(selector: string, at: string[] = []): Record<string, string> {
  const found = rules.filter(
    (r) =>
      squash(r.selector) === squash(selector) &&
      squash(r.at.join("|")) === squash(at.join("|")),
  );
  return Object.assign({}, ...found.map((r) => r.decls));
}

function rootVar(name: string): string {
  return document.documentElement.style.getPropertyValue(name);
}

/**
 * jsdom has no layout. Only the bar under test gets a height: elements
 * matching `selector` are `px` tall, every other element 0.
 */
let heightSpy: PropertyDescriptor | undefined;
function mockBarHeight(selector: string, px: number) {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return this.matches(selector) ? px : 0;
    },
  });
}

beforeEach(() => {
  resetStickyFootersForTest();
  heightSpy = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "offsetHeight",
  );
});

afterEach(() => {
  cleanup();
  resetStickyFootersForTest();
  if (heightSpy)
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", heightSpy);
});

describe("the shared sticky focus rule (globals.css)", () => {
  it("defines the edge variables, 0 by default", () => {
    expect(decls(":root")).toMatchObject({
      "--app-header-height": "0px",
      "--sticky-top": "0px",
      "--sticky-bottom": "0px",
    });
    expect(STICKY_EDGE_VARS).toEqual({
      top: "--sticky-top",
      bottom: "--sticky-bottom",
    });
  });

  it("gives the mobile header its 56px below md, the height of MobileTopBar", () => {
    expect(decls(":root", ["@media (width < 48rem)"])).toMatchObject({
      "--app-header-height": "3.5rem",
    });
    render(<MobileTopBar />);
    const header = screen.getByRole("banner");
    expect(header).toHaveClass("fixed", "top-0", "h-14", "md:hidden");
  });

  it("pads the page scroll by the bars at both edges, on app pages only", () => {
    const app = decls(`html:has(#${MAIN_CONTENT_ID})`);
    expect(app["scroll-padding-top"]).toBe(
      squash("calc(var(--app-header-height) + var(--sticky-top) + 0.5rem)"),
    );
    expect(app["scroll-padding-bottom"]).toBe(
      squash("calc(var(--sticky-bottom) + 0.5rem)"),
    );
    // Public and auth pages (no AppShell, no #main-content) keep their own.
    const unscoped = rules.filter(
      (r) =>
        /(^|,)\s*html\s*(,|$)/.test(r.selector) &&
        Object.keys(r.decls).some((d) => d.startsWith("scroll-padding")),
    );
    expect(unscoped).toEqual([]);
  });

  it("names the AppShell skip-link target by MAIN_CONTENT_ID", () => {
    const ids = new Set(css.match(/#[A-Za-z][\w-]*/g));
    expect(ids).toContain(`#${MAIN_CONTENT_ID}`);
    expect(decls(`#${MAIN_CONTENT_ID}:focus-visible`)).toMatchObject({
      outline: "none",
    });
  });

  it("keeps focus inside a stuck bar from scrolling the page", () => {
    // The bar's own controls are moved out of the padded band by the same amount.
    expect(
      decls(':is([data-sticky-bar="top"], [data-sticky-bar="top"] *)'),
    ).toEqual({
      "scroll-margin-top": squash("calc(-1 * (var(--sticky-top) + 0.5rem))"),
      "scroll-margin-bottom": squash("calc(var(--sticky-top) + 0.5rem)"),
    });
    expect(
      decls(':is([data-sticky-bar="bottom"], [data-sticky-bar="bottom"] *)'),
    ).toEqual({
      "scroll-margin-top": squash("calc(var(--sticky-bottom) + 0.5rem)"),
      "scroll-margin-bottom": squash(
        "calc(-1 * (var(--sticky-bottom) + 0.5rem))",
      ),
    });
  });
});

describe("the focus outline (globals.css)", () => {
  it("draws tab and menu row outlines inset, so a scrolling box never clips them", () => {
    expect(
      decls(
        ':is([role="tab"], [role="menuitem"], [role="menuitemradio"], [data-focus-inset]):focus-visible',
      ),
    ).toEqual({
      "outline-offset": "-2px",
    });
  });
});

describe("the mobile dialog panel", () => {
  it("pads its scroll by the measured height of its action bar", async () => {
    mockBarHeight("[data-modal-actions]", 76);
    const { rerender } = render(
      <Dialog isOpen onClose={() => {}} title="Rename">
        <input aria-label="Name" />
      </Dialog>,
    );
    const panel = document.querySelector<HTMLElement>("[data-dialog-panel]")!;
    expect(panel.className).toContain(
      "max-md:scroll-pb-[calc(var(--kb-offset,0px)+var(--modal-actions-height,0px)+0.5rem)]",
    );
    expect(panel.className).not.toContain("6rem");
    // No action bar yet.
    expect(panel.style.getPropertyValue(MODAL_ACTIONS_HEIGHT_VAR)).toBe("0px");

    rerender(
      <Dialog isOpen onClose={() => {}} title="Rename">
        <input aria-label="Name" />
        <div data-modal-actions="">
          <button type="button">Save</button>
        </div>
      </Dialog>,
    );
    await waitFor(() =>
      expect(panel.style.getPropertyValue(MODAL_ACTIONS_HEIGHT_VAR)).toBe(
        "76px",
      ),
    );
  });
});

describe("A's sticky bars set their variable", () => {
  it("the Campaign publish bar sets --sticky-bottom (and the toast offset) and clears it", () => {
    mockBarHeight("[data-publish-bar]", 64);
    const { unmount } = render(
      <PublishBar actions={<button type="button">Approve</button>} />,
    );
    expect(rootVar("--sticky-bottom")).toBe("64px");
    expect(rootVar("--toast-bottom")).toBe("80px");
    unmount();
    expect(rootVar("--sticky-bottom")).toBe("");
    expect(rootVar("--toast-bottom")).toBe("");
  });

  it("an embedded publish bar sets nothing: the outer bar holds the offset", () => {
    mockBarHeight("[data-publish-bar]", 64);
    render(<PublishBar embedded />);
    expect(rootVar("--sticky-bottom")).toBe("");
  });

  it("the Campaign page's mobile tab list sets --sticky-top and clears it", () => {
    mockBarHeight('[data-sticky-bar="top"]', 64);
    const { unmount } = renderCampaign();
    const bar = document.querySelector('[data-sticky-bar="top"]');
    expect(bar?.querySelector("[role=tablist]")).toHaveAccessibleName(
      "Campaign sections",
    );
    // Sticks under the mobile header, whatever its height.
    expect(bar).toHaveClass(
      "sticky",
      "top-[var(--app-header-height)]",
      "md:hidden",
    );
    expect(bar).not.toHaveClass("top-14");
    expect(rootVar("--sticky-top")).toBe("64px");
    // The page no longer sets its own scroll padding: the shared rule does.
    expect(document.documentElement.style.scrollPaddingBottom).toBe("");
    unmount();
    expect(rootVar("--sticky-top")).toBe("");
  });

  it("the Campaign page pads the mobile article box by the measured editor toolbar", async () => {
    mockBarHeight("[data-editor-toolbar]", 52);
    renderCampaign();
    const box = document.querySelector<HTMLElement>("[data-blog-scroll]")!;
    expect(box.className).toContain(
      "max-md:scroll-pt-[var(--editor-toolbar-height,0px)]",
    );
    expect(box.className).not.toContain("scroll-pt-16");
    await waitFor(() =>
      expect(box.style.getPropertyValue("--editor-toolbar-height")).toBe(
        "52px",
      ),
    );
  });
});

function renderCampaign() {
  const campaign = {
    id: "campaign-123",
    client_id: "client-456",
    brain_dump: "notes",
    blog_html: "<h1>Spring launch</h1><p>Body</p>",
    x_post: "x post",
    linkedin_post: null,
    image_url: null,
    image_alt: null,
    status: "pending_approval",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
    generation_job_status: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
  } as Campaign;
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ApprovalGateClient campaign={campaign} />
    </QueryClientProvider>,
  );
}
