import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { DocumentRenderPanel } from "@/components/campaigns/DocumentRenderPanel";
import { useRegenerateDocument } from "@/hooks/useCampaignPostFormats";
import { useJobStatus } from "@/hooks/useJobStatus";
import type { CampaignPostFormatState } from "@/lib/types";

vi.mock("@/hooks/useCampaignPostFormats", () => ({ useRegenerateDocument: vi.fn() }));
vi.mock("@/hooks/useJobStatus", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useJobStatus")>();
  return { ...actual, useJobStatus: vi.fn() };
});

const mutate = vi.fn();

const CONTENT = {
  title: "Ship a month of content",
  text: "Post text",
  slides: [
    { title: "One", body: "A" },
    { title: "Two", body: "B" },
  ],
};

function state(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "linkedin",
    post_format: "document",
    available_formats: ["feed", "multi_image", "poll", "document"],
    locked: false,
    content: CONTENT,
    validation: { valid: true, messages: [] },
    publish_ready: false,
    publishable_formats: ["feed", "multi_image", "poll"],
    document: { status: "ready", url: "https://cdn.example/doc.pdf", page_count: 3, slide_count: 2 },
    ...overrides,
  };
}

function renderPanel(props: Partial<Parameters<typeof DocumentRenderPanel>[0]> = {}) {
  return render(
    <DocumentRenderPanel
      campaignId="c1"
      platform="linkedin"
      formatState={state()}
      jobId={null}
      onJobStarted={vi.fn()}
      onJobSettled={vi.fn()}
      {...props}
    />
  );
}

// Story 28.9: minimal read-only Document state (drafting indicator, slide
// count, link to the PDF, plain error with a retry). The preview is 28.11.
describe("DocumentRenderPanel", () => {
  beforeEach(() => {
    mutate.mockReset();
    vi.mocked(useRegenerateDocument).mockReturnValue({ mutate, isPending: false } as never);
    vi.mocked(useJobStatus).mockReturnValue({ job: { id: "j", status: "in_progress" } as never, isPolling: true, error: null });
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    });
  });

  it("shows the title, slide count, and a link that opens the PDF", () => {
    renderPanel();
    expect(screen.getByText("Ship a month of content")).toBeInTheDocument();
    expect(screen.getByText(/2 slides, 3 PDF pages with the cover/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Open the PDF/ });
    expect(link).toHaveAttribute("href", "https://cdn.example/doc.pdf");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("shows the drafting indicator while the job drafts or renders", () => {
    const { container } = renderPanel({
      jobId: "j1",
      formatState: state({ content: {}, document: { status: "rendering" } }),
    });
    expect(screen.queryByRole("link", { name: /Open the PDF/ })).not.toBeInTheDocument();
    // The drafting indicator replaces the panel and polls the job.
    expect(container.querySelector("[data-document-panel]")).toBeNull();
    expect(container.textContent?.length ?? 0).toBeGreaterThan(0);
    expect(vi.mocked(useJobStatus)).toHaveBeenCalledWith("j1");
  });

  it("shows a plain error and retries the render without redrafting", () => {
    renderPanel({
      formatState: state({
        document: { status: "failed", error: "The PDF could not be created. Try again in a moment." },
        validation: { valid: false, messages: ["The PDF could not be created. Try again in a moment."] },
      }),
    });
    const alerts = screen.getAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toHaveTextContent("The PDF could not be created. Try again in a moment.");
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    expect(mutate).toHaveBeenCalledWith({ platform: "linkedin", redraft: false }, expect.any(Object));
  });

  it("offers new slides before approval and nothing in read-only mode", () => {
    const { unmount } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /Create new slides/ }));
    expect(mutate).toHaveBeenCalledWith({ platform: "linkedin", redraft: true }, expect.any(Object));
    unmount();
    renderPanel({ readOnly: true });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the PDF/ })).toBeInTheDocument();
  });

  it("says when characters were replaced and when the slides changed", () => {
    renderPanel({
      formatState: state({
        document: { status: "ready", url: "u", page_count: 3, stale: true, replaced_characters: 2 },
      }),
    });
    expect(screen.getByText(/show as a question mark/)).toBeInTheDocument();
    expect(screen.getByText(/The slides changed after the PDF was made/)).toBeInTheDocument();
  });

  it("uses no em-dash or double-dash in its copy", () => {
    const { container } = renderPanel({
      formatState: state({ document: { status: "ready", url: "u", stale: true, replaced_characters: 1 } }),
    });
    expect(container.textContent).not.toMatch(/—|--/);
  });
  // Story 28.10: publish outcome on the panel.
  it("shows the published state with a link to the LinkedIn post and hides regenerate", () => {
    renderPanel({
      formatState: state({
        status: "published",
        document: {
          status: "ready",
          url: "u",
          page_count: 3,
          published: true,
          permalink: "https://www.linkedin.com/feed/update/urn:li:share:1",
        },
      }),
    });
    expect(screen.getByText("Published on LinkedIn")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /View the post on LinkedIn/ });
    expect(link).toHaveAttribute("href", "https://www.linkedin.com/feed/update/urn:li:share:1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(screen.queryByRole("button", { name: /Create new slides/ })).not.toBeInTheDocument();
  });

  it("shows the plain publish failure reason as an alert", () => {
    renderPanel({
      formatState: state({
        status: "failed",
        document: {
          status: "ready",
          url: "u",
          page_count: 3,
          publish_error: "LinkedIn did not finish processing the Document PDF in time. Try publishing again.",
        },
      }),
    });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Publishing to LinkedIn failed");
    expect(alert).toHaveTextContent(/did not finish processing/);
    expect(screen.getByRole("button", { name: /Create new slides/ })).toBeInTheDocument();
  });
});
