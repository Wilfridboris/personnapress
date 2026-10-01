import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { FormatDraftPreview } from "@/components/campaigns/FormatDraftPreview";

// Story 27.7, I/O matrix row "Draft complete": the composer renders the drafted
// thread/poll read-only (thread = ordered posts with per-post counts; poll =
// question + options + duration). No editing (editors are Story 27.11).

describe("FormatDraftPreview", () => {
  it("renders a thread as ordered posts with per-post X counts", () => {
    render(
      <FormatDraftPreview
        format="thread"
        content={{ posts: [{ text: "Hook line" }, { text: "Follow-up with more detail" }] }}
      />
    );

    const items = screen.getByRole("list", { name: "Thread posts" });
    expect(items).toBeInTheDocument();
    expect(screen.getByText("Post 1 of 2")).toBeInTheDocument();
    expect(screen.getByText("Post 2 of 2")).toBeInTheDocument();
    expect(screen.getByText("Hook line")).toBeInTheDocument();
    // Per-post counter uses the X weighted count against the 280 limit.
    expect(screen.getByText("9 / 280")).toBeInTheDocument(); // "Hook line" = 9 chars
  });

  it("renders a poll as question, options, and a readable duration", () => {
    render(
      <FormatDraftPreview
        format="poll"
        content={{
          question: "Which matters most for your launch?",
          options: ["Speed", "Polish", "Price"],
          duration_minutes: 1440,
        }}
      />
    );

    expect(screen.getByText("Which matters most for your launch?")).toBeInTheDocument();
    const options = screen.getByRole("list", { name: "Poll options" });
    expect(options).toBeInTheDocument();
    expect(screen.getByText("Speed")).toBeInTheDocument();
    expect(screen.getByText("Polish")).toBeInTheDocument();
    expect(screen.getByText("Price")).toBeInTheDocument();
    expect(screen.getByText("1 day")).toBeInTheDocument(); // 1440 minutes
  });

  it("renders nothing when thread content is empty", () => {
    const { container } = render(
      <FormatDraftPreview format="thread" content={{}} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing when poll content is missing a question", () => {
    const { container } = render(
      <FormatDraftPreview format="poll" content={null} />
    );
    expect(container).toBeEmptyDOMElement();
  });
});
