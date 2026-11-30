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

  it("turns the per-post counter danger at the 95% threshold (266 of 280)", () => {
    render(
      <FormatDraftPreview
        format="thread"
        content={{ posts: [{ text: "a".repeat(265) }, { text: "b".repeat(266) }] }}
      />
    );

    // 265 chars is below the 95% danger threshold -> graphite.
    const below = screen.getByText("265 / 280");
    expect(below.className).toContain("text-graphite");
    expect(below.className).not.toContain("text-danger");

    // 266 chars is exactly at the threshold -> danger.
    const atThreshold = screen.getByText("266 / 280");
    expect(atThreshold.className).toContain("text-danger");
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

  // Story 27.8: inline pre-publish validation messages on the review surface.
  it("renders inline validation messages when a leg is invalid", () => {
    render(
      <FormatDraftPreview
        format="poll"
        content={{
          question: "Which matters most?",
          options: ["Only one"],
          duration_minutes: 0,
        }}
        validation={{
          valid: false,
          messages: [
            "A poll needs between 2 and 4 options.",
            "A poll needs a duration.",
          ],
        }}
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toBeInTheDocument();
    expect(screen.getByText("A poll needs between 2 and 4 options.")).toBeInTheDocument();
    expect(screen.getByText("A poll needs a duration.")).toBeInTheDocument();
  });

  it("renders no alert when validation is valid or absent", () => {
    const { rerender } = render(
      <FormatDraftPreview
        format="poll"
        content={{ question: "Q?", options: ["A", "B"], duration_minutes: 1440 }}
        validation={{ valid: true, messages: [] }}
      />
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    rerender(
      <FormatDraftPreview
        format="poll"
        content={{ question: "Q?", options: ["A", "B"], duration_minutes: 1440 }}
      />
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("words LinkedIn poll durations in LinkedIn's terms (Story 28.8)", () => {
    const { rerender } = render(
      <FormatDraftPreview
        format="poll"
        platform="linkedin"
        content={{ question: "Which?", options: ["a", "b"], duration_minutes: 10080 }}
      />
    );
    expect(screen.getByText("1 week")).toBeInTheDocument();
    rerender(
      <FormatDraftPreview
        format="poll"
        platform="linkedin"
        content={{ question: "Which?", options: ["a", "b"], duration_minutes: 20160 }}
      />
    );
    expect(screen.getByText("2 weeks")).toBeInTheDocument();
    rerender(
      <FormatDraftPreview
        format="poll"
        content={{ question: "Which?", options: ["a", "b"], duration_minutes: 10080 }}
      />
    );
    expect(screen.getByText("7 days")).toBeInTheDocument();
  });
});
