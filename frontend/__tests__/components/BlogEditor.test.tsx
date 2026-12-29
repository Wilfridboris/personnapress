import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { BlogEditor, _DOMPURIFY_CONFIG } from "@/components/campaigns/BlogEditor";
import { SaveTracker, SaveTrackerProvider } from "@/lib/saveTracker";

// Mock @tiptap/react
const mockChain = {
  focus: vi.fn().mockReturnThis(),
  toggleBold: vi.fn().mockReturnThis(),
  toggleItalic: vi.fn().mockReturnThis(),
  toggleHeading: vi.fn().mockReturnThis(),
  toggleBlockquote: vi.fn().mockReturnThis(),
  extendMarkRange: vi.fn().mockReturnThis(),
  setLink: vi.fn().mockReturnThis(),
  unsetLink: vi.fn().mockReturnThis(),
  undo: vi.fn().mockReturnThis(),
  setImage: vi.fn().mockReturnThis(),
  deleteSelection: vi.fn().mockReturnThis(),
  updateAttributes: vi.fn().mockReturnThis(),
  insertContent: vi.fn().mockReturnThis(),
  run: vi.fn(),
};

const mockEditor = {
  chain: vi.fn(() => mockChain),
  // Typed param (non-optional string) is required so `mockImplementation((type) => type === "link")`
  // type-checks; `void type` marks it intentionally unused.
  isActive: vi.fn((type: string): boolean => { void type; return false; }),
  can: vi.fn(() => ({ undo: () => true })),
  getHTML: vi.fn(() => "<p>edited content</p>"),
  getAttributes: vi.fn(() => ({})),
  isEmpty: false,
  getText: vi.fn(() => "edited content"),
  destroy: vi.fn(),
  state: { selection: { from: 0 }, doc: { nodeAt: vi.fn(() => null), descendants: vi.fn() } },
};

vi.mock("@tiptap/react", () => ({
  useEditor: vi.fn((opts?: { onUpdate?: (args: { editor: typeof mockEditor }) => void }) => {
    if (opts?.onUpdate) {
      (mockEditor as unknown as Record<string, unknown>)._triggerUpdate = () =>
        opts.onUpdate?.({ editor: mockEditor });
    }
    return mockEditor;
  }),
  useEditorState: vi.fn(({ selector }: { editor: unknown; selector: (ctx: { editor: typeof mockEditor }) => unknown }) =>
    selector({ editor: mockEditor }),
  ),
  EditorContent: ({ editor }: { editor: unknown }) =>
    editor ? <div data-testid="editor-content">editor</div> : null,
}));

vi.mock("@tiptap/starter-kit", () => ({
  default: { configure: vi.fn(() => ({})) },
}));
vi.mock("@tiptap/extension-link", () => ({
  default: { configure: vi.fn(() => ({})) },
}));
vi.mock("@tiptap/extension-image", () => ({
  default: { configure: vi.fn(() => ({})) },
}));
vi.mock("dompurify", () => ({
  default: { sanitize: vi.fn((html: string) => html) },
}));
vi.mock("@/components/ui/Modal", () => ({
  Modal: ({ isOpen, children }: { isOpen: boolean; children: React.ReactNode }) =>
    isOpen ? <div data-testid="modal">{children}</div> : null,
}));

// Mock campaignsApi and imagesApi
vi.mock("@/lib/api", () => ({
  campaignsApi: {
    patch: vi.fn(),
  },
  imagesApi: {
    upload: vi.fn(),
  },
}));

// Mock useUIStore
const mockAddToast = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) =>
    selector({ addToast: mockAddToast }),
}));

describe("BlogEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders toolbar when readOnly=false", () => {
    render(
      <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />,
    );
    expect(screen.getByRole("toolbar", { name: /text formatting/i })).toBeInTheDocument();
  });

  it("does NOT render toolbar when readOnly=true", () => {
    render(
      <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={true} />,
    );
    expect(screen.queryByRole("toolbar")).not.toBeInTheDocument();
  });

  it("renders editor content area", () => {
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />);
    expect(screen.getByTestId("editor-content")).toBeInTheDocument();
  });

  // s22: no Save button; each edit autosaves to the Campaign 800 ms after typing stops.
  async function edit() {
    const { useEditor } = await import("@tiptap/react");
    const opts = vi.mocked(useEditor).mock.calls[0]?.[0];
    act(() => {
      opts?.onUpdate?.({ editor: mockEditor } as unknown as Parameters<NonNullable<typeof opts.onUpdate>>[0]);
    });
  }

  it("has no Save button", () => {
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    expect(screen.queryByRole("button", { name: /save/i })).not.toBeInTheDocument();
  });

  it("autosaves the sanitized html after an edit and reports the saved Campaign", async () => {
    const { campaignsApi } = await import("@/lib/api");
    const saved = { id: "camp-1", status: "pending_approval" };
    const patchMock = vi.mocked(campaignsApi.patch).mockResolvedValue(saved as never);
    const onSaved = vi.fn();
    const tracker = new SaveTracker();
    render(
      <SaveTrackerProvider tracker={tracker}>
        <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" onSaved={onSaved} />
      </SaveTrackerProvider>,
    );
    await edit();
    expect(tracker.hasUnsaved()).toBe(true);
    expect(patchMock).not.toHaveBeenCalled();
    await act(async () => {
      await tracker.flushAll();
    });
    expect(patchMock).toHaveBeenCalledWith("camp-1", { blog_html: "<p>edited content</p>" });
    expect(onSaved).toHaveBeenCalledWith(saved);
    expect(tracker.hasUnsaved()).toBe(false);
    expect(mockAddToast).not.toHaveBeenCalled();
  });

  it("saves on its own once typing stops", async () => {
    const { campaignsApi } = await import("@/lib/api");
    const patchMock = vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />);
    await edit();
    await waitFor(() => expect(patchMock).toHaveBeenCalledTimes(1), { timeout: 2000 });
  });

  it("keeps a refused save as not saved, without a toast", async () => {
    const { campaignsApi } = await import("@/lib/api");
    vi.mocked(campaignsApi.patch).mockRejectedValue(new Error("Network error"));
    const tracker = new SaveTracker();
    render(
      <SaveTrackerProvider tracker={tracker}>
        <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />
      </SaveTrackerProvider>,
    );
    await edit();
    let ok = true;
    await act(async () => {
      ok = await tracker.flushAll();
    });
    expect(ok).toBe(false);
    expect(tracker.getSummary().status).toBe("error");
    expect(mockAddToast).not.toHaveBeenCalled();
  });

  it("does not save when read-only or without a Campaign", async () => {
    const { campaignsApi } = await import("@/lib/api");
    const onContentChange = vi.fn();
    const tracker = new SaveTracker();
    render(
      <SaveTrackerProvider tracker={tracker}>
        <BlogEditor initialHtml="<p>Hello</p>" campaignId="" clientId="client-1" onContentChange={onContentChange} />
      </SaveTrackerProvider>,
    );
    await edit();
    expect(onContentChange).toHaveBeenCalled();
    expect(tracker.hasUnsaved()).toBe(false);
    expect(campaignsApi.patch).not.toHaveBeenCalled();
  });

  it("saves on blur before the 800 ms wait ends", async () => {
    vi.useFakeTimers();
    try {
      const { campaignsApi } = await import("@/lib/api");
      const patchMock = vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);
      const tracker = new SaveTracker();
      render(
        <SaveTrackerProvider tracker={tracker}>
          <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />
        </SaveTrackerProvider>,
      );
      await edit();
      act(() => vi.advanceTimersByTime(100));
      expect(patchMock).not.toHaveBeenCalled();
      await act(async () => {
        fireEvent.focusOut(screen.getByTestId("editor-content"));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(patchMock).toHaveBeenCalledTimes(1);
      expect(tracker.hasUnsaved()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks for text instead of saving an emptied article, without blocking Approve", async () => {
    const { campaignsApi } = await import("@/lib/api");
    const tracker = new SaveTracker();
    mockEditor.isEmpty = true;
    try {
      render(
        <SaveTrackerProvider tracker={tracker}>
          <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />
        </SaveTrackerProvider>,
      );
      await edit();
      expect(screen.getByText("Add article text to save it.")).toBeInTheDocument();
      expect(tracker.getSummary().status).not.toBe("error");
      let ok = false;
      await act(async () => {
        ok = await tracker.flushAll();
      });
      // Approve waits on flushAll: it goes ahead.
      expect(ok).toBe(true);
      expect(tracker.getSummary().status).not.toBe("error");
      expect(campaignsApi.patch).not.toHaveBeenCalled();
    } finally {
      mockEditor.isEmpty = false;
    }
  });

  it("keeps unsaved article text as not saved when it turns read-only", async () => {
    const tracker = new SaveTracker();
    const { rerender } = render(
      <SaveTrackerProvider tracker={tracker}>
        <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" />
      </SaveTrackerProvider>,
    );
    await edit();
    rerender(
      <SaveTrackerProvider tracker={tracker}>
        <BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly />
      </SaveTrackerProvider>,
    );
    expect(tracker.status("campaign-article")).toBe("error");
    expect(tracker.hasUnsaved()).toBe(true);
  });

  it("renders Insert image toolbar button", () => {
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    expect(screen.getByRole("button", { name: /insert image/i })).toBeInTheDocument();
  });

  // ── Link dialog tests ──────────────────────────────────────────────────────

  it("clicking Link2 toolbar button opens the link modal with Nofollow selected by default", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    expect(screen.getByTestId("modal")).toBeInTheDocument();
    expect(screen.getByText("Insert link")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^nofollow$/i })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^dofollow$/i })).toHaveAttribute("aria-pressed", "false");
  });

  it("confirming with valid URL and Nofollow (default) calls setLink with nofollow rel", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.change(screen.getByPlaceholderText("https://example.com"), {
      target: { value: "https://example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /insert link/i }));
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://example.com",
      rel: "nofollow noopener noreferrer",
      target: "_blank",
    });
    expect(mockChain.run).toHaveBeenCalled();
  });

  it("switching to Dofollow and confirming calls setLink with noopener rel only", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.change(screen.getByPlaceholderText("https://example.com"), {
      target: { value: "https://example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^dofollow$/i }));
    fireEvent.click(screen.getByRole("button", { name: /insert link/i }));
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://example.com",
      rel: "noopener noreferrer",
      target: undefined,
    });
    expect(mockChain.run).toHaveBeenCalled();
  });

  it("pre-populates URL and selects Nofollow when editing an existing nofollow link", () => {
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://x.com", rel: "nofollow noopener noreferrer" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    const urlInput = screen.getByPlaceholderText("https://example.com") as HTMLInputElement;
    expect(urlInput.value).toBe("https://x.com");
    const nofollowBtn = screen.getByRole("button", { name: /^nofollow$/i });
    expect(nofollowBtn).toHaveAttribute("aria-pressed", "true");
  });

  it("shows Remove link button when editing existing link; clicking it calls unsetLink", () => {
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://x.com", rel: "nofollow noopener noreferrer" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    const removeBtn = screen.getByRole("button", { name: /remove link/i });
    expect(removeBtn).toBeInTheDocument();
    fireEvent.click(removeBtn);
    expect(mockChain.unsetLink).toHaveBeenCalled();
    expect(mockChain.run).toHaveBeenCalled();
  });

  it("confirm button is disabled when URL is empty", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    const confirmBtn = screen.getByRole("button", { name: /insert link/i });
    expect(confirmBtn).toBeDisabled();
  });

  it("confirm button is disabled when URL starts with javascript:", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.change(screen.getByPlaceholderText("https://example.com"), {
      target: { value: "javascript:alert(1)" },
    });
    expect(screen.getByRole("button", { name: /insert link/i })).toBeDisabled();
  });

  it("confirm button is enabled when URL starts with https://", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.change(screen.getByPlaceholderText("https://example.com"), {
      target: { value: "https://valid.com" },
    });
    expect(screen.getByRole("button", { name: /insert link/i })).not.toBeDisabled();
  });

  it("pre-populates URL and selects Dofollow when editing an existing dofollow link", () => {
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://y.com", rel: "noopener noreferrer" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    const urlInput = screen.getByPlaceholderText("https://example.com") as HTMLInputElement;
    expect(urlInput.value).toBe("https://y.com");
    expect(screen.getByRole("button", { name: /^dofollow$/i })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^nofollow$/i })).toHaveAttribute("aria-pressed", "false");
  });

  it.each([
    ["mailto:user@example.com"],
    ["/relative-path"],
    ["#anchor"],
  ])("confirm button is enabled for valid prefix: %s", (url) => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.change(screen.getByPlaceholderText("https://example.com"), { target: { value: url } });
    expect(screen.getByRole("button", { name: /insert link/i })).not.toBeDisabled();
  });

  it("pressing Enter with a valid URL submits the link", () => {
    mockEditor.isActive.mockReturnValue(false);
    mockEditor.getAttributes.mockReturnValue({});
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    const urlInput = screen.getByPlaceholderText("https://example.com");
    fireEvent.change(urlInput, { target: { value: "https://enter-test.com" } });
    fireEvent.keyDown(urlInput, { key: "Enter" });
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://enter-test.com",
      rel: "nofollow noopener noreferrer",
      target: "_blank",
    });
    expect(mockChain.run).toHaveBeenCalled();
  });

  // ── Link type persistence when editing an existing link ────────────────────
  // Regression: setLink is setMark with no range extension, so on a collapsed
  // cursor inside an existing link it only sets stored marks and never rewrites
  // the link's rel. handleLinkConfirm must extendMarkRange("link") first.
  // See spec-fix-link-type-toggle-persistence.md.

  it("editing an existing link extends the mark range before setLink so the whole link is rewritten", () => {
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://x.com", rel: "nofollow noopener noreferrer" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    // Flip the existing nofollow link to dofollow, then confirm.
    fireEvent.click(screen.getByRole("button", { name: /^dofollow$/i }));
    fireEvent.click(screen.getByRole("button", { name: /update link/i }));
    expect(mockChain.extendMarkRange).toHaveBeenCalledWith("link");
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://x.com",
      rel: "noopener noreferrer",
      target: undefined,
    });
    expect(mockChain.run).toHaveBeenCalled();
  });

  it("editing a link with no rel (token-API published) flips it to dofollow", () => {
    // Token-API links arrive as <a href> with no rel; openLinkDialog shows them
    // as Nofollow. Switching to Dofollow must rewrite the whole existing link.
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://token.example" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    expect(screen.getByRole("button", { name: /^nofollow$/i })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /^dofollow$/i }));
    fireEvent.click(screen.getByRole("button", { name: /update link/i }));
    expect(mockChain.extendMarkRange).toHaveBeenCalledWith("link");
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://token.example",
      rel: "noopener noreferrer",
      target: undefined,
    });
  });

  it("flipping an existing dofollow link to nofollow adds target=_blank and extends the mark range", () => {
    mockEditor.isActive.mockImplementation((type: string) => type === "link");
    mockEditor.getAttributes.mockReturnValue({ href: "https://y.com", rel: "noopener noreferrer" });
    render(<BlogEditor initialHtml="<p>Hello</p>" campaignId="camp-1" clientId="client-1" readOnly={false} />);
    fireEvent.click(screen.getByRole("button", { name: /insert or edit link/i }));
    fireEvent.click(screen.getByRole("button", { name: /^nofollow$/i }));
    fireEvent.click(screen.getByRole("button", { name: /update link/i }));
    expect(mockChain.extendMarkRange).toHaveBeenCalledWith("link");
    expect(mockChain.setLink).toHaveBeenCalledWith({
      href: "https://y.com",
      rel: "nofollow noopener noreferrer",
      target: "_blank",
    });
  });
});

// ---------------------------------------------------------------------------
// Story 12.10: _DOMPURIFY_CONFIG mirrors backend allowlist (AC 7)
// ---------------------------------------------------------------------------
describe("_DOMPURIFY_CONFIG", () => {
  it("allows the table family tags added in 12.10", () => {
    const tags = _DOMPURIFY_CONFIG.ALLOWED_TAGS as string[];
    for (const tag of ["table", "thead", "tbody", "tr", "td", "th", "caption"]) {
      expect(tags).toContain(tag);
    }
  });

  it("allows h5 and h6 (full heading depth)", () => {
    const tags = _DOMPURIFY_CONFIG.ALLOWED_TAGS as string[];
    expect(tags).toContain("h5");
    expect(tags).toContain("h6");
  });

  it("allows strikethrough tags s and del", () => {
    const tags = _DOMPURIFY_CONFIG.ALLOWED_TAGS as string[];
    expect(tags).toContain("s");
    expect(tags).toContain("del");
  });

  it("allows hr (horizontal rule)", () => {
    const tags = _DOMPURIFY_CONFIG.ALLOWED_TAGS as string[];
    expect(tags).toContain("hr");
  });

  it("allows table cell attributes colspan, rowspan, align, scope", () => {
    const attrs = _DOMPURIFY_CONFIG.ALLOWED_ATTR as string[];
    for (const attr of ["colspan", "rowspan", "align", "scope"]) {
      expect(attrs).toContain(attr);
    }
  });

  it("still forbids style (alignment must not reopen style injection)", () => {
    const forbidden = _DOMPURIFY_CONFIG.FORBID_ATTR as string[];
    expect(forbidden).toContain("style");
  });
});
