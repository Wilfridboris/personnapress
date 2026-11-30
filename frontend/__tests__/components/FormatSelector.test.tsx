import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

import { FormatSelector } from "@/components/campaigns/FormatSelector";
import type { PostFormat } from "@/lib/types";

const ALL: PostFormat[] = ["feed", "poll", "thread"];

describe("FormatSelector", () => {
  it("renders a radio for each available format with Feed/Poll/Thread labels", () => {
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(screen.getByRole("radio", { name: "Feed" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Poll" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Thread" })).toBeInTheDocument();
  });

  it("marks the active format as checked", () => {
    render(
      <FormatSelector
        platform="x"
        value="thread"
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(screen.getByRole("radio", { name: "Thread" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Feed" })).toHaveAttribute("aria-checked", "false");
  });

  it("renders nothing when only one format is available", () => {
    const { container } = render(
      <FormatSelector
        platform="instagram"
        value="feed"
        availableFormats={["feed"]}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("calls onSelect with the chosen format on click", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={onSelect}
      />
    );
    fireEvent.click(screen.getByRole("radio", { name: "Poll" }));
    expect(onSelect).toHaveBeenCalledWith("poll");
  });

  it("disables controls and does not call onSelect when locked", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="thread"
        availableFormats={ALL}
        locked={true}
        onSelect={onSelect}
      />
    );
    const feed = screen.getByRole("radio", { name: "Feed" });
    expect(feed).toBeDisabled();
    fireEvent.click(feed);
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByText("Format cannot change after publishing.")).toBeInTheDocument();
  });

  it("uses roving tabindex: only the selected radio is a tab stop", () => {
    render(
      <FormatSelector
        platform="x"
        value="thread"
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(screen.getByRole("radio", { name: "Thread" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "Feed" })).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("radio", { name: "Poll" })).toHaveAttribute("tabindex", "-1");
  });

  it("falls back to the first radio as tab stop when nothing is selected", () => {
    render(
      <FormatSelector
        platform="x"
        value={"none" as PostFormat}
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(screen.getByRole("radio", { name: "Feed" })).toHaveAttribute("tabindex", "0");
  });

  it("moves selection with arrow keys (selection follows focus), wrapping at ends", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={onSelect}
      />
    );
    const feed = screen.getByRole("radio", { name: "Feed" });

    // ArrowRight -> next (poll)
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    expect(onSelect).toHaveBeenLastCalledWith("poll");

    // ArrowDown behaves like ArrowRight
    fireEvent.keyDown(feed, { key: "ArrowDown" });
    expect(onSelect).toHaveBeenLastCalledWith("poll");

    // ArrowLeft from the first wraps to the last (thread)
    fireEvent.keyDown(feed, { key: "ArrowLeft" });
    expect(onSelect).toHaveBeenLastCalledWith("thread");

    // ArrowUp behaves like ArrowLeft
    fireEvent.keyDown(feed, { key: "ArrowUp" });
    expect(onSelect).toHaveBeenLastCalledWith("thread");
  });

  it("still selects on Enter and Space", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={onSelect}
      />
    );
    const poll = screen.getByRole("radio", { name: "Poll" });
    fireEvent.keyDown(poll, { key: "Enter" });
    expect(onSelect).toHaveBeenLastCalledWith("poll");
    fireEvent.keyDown(poll, { key: " " });
    expect(onSelect).toHaveBeenLastCalledWith("poll");
  });

  it("does not move selection with arrows when locked", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={true}
        onSelect={onSelect}
      />
    );
    fireEvent.keyDown(screen.getByRole("radio", { name: "Feed" }), { key: "ArrowRight" });
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("contains no em-dashes, double-dashes, or exclamation marks in copy", () => {
    const { container } = render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={true}
        onSelect={vi.fn()}
      />
    );
    const text = container.textContent ?? "";
    expect(text).not.toContain("—"); // em-dash
    expect(text).not.toContain("--");
    expect(text).not.toContain("!");
  });

  // Story 28.2: formats with no publisher yet are marked "Publishing soon".
  it("marks formats outside publishableFormats as Publishing soon, keeping the format name as the accessible name", () => {
    render(
      <FormatSelector
        platform="instagram"
        value="feed"
        availableFormats={["feed", "carousel"]}
        publishableFormats={["feed"]}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    const carousel = screen.getByRole("radio", { name: "Carousel" });
    expect(carousel).toHaveTextContent("Publishing soon");
    expect(carousel).toHaveAccessibleDescription("Publishing soon");
    const feed = screen.getByRole("radio", { name: "Feed" });
    expect(feed).not.toHaveTextContent("Publishing soon");
    expect(feed).not.toHaveAttribute("aria-describedby");
  });

  it("shows no Publishing soon text when publishableFormats is omitted", () => {
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={["feed", "multi_image"]}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    expect(screen.queryByText("Publishing soon")).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Multi-image" })).toBeInTheDocument();
  });

  it("labels the Instagram Story format (Story 28.6)", () => {
    render(
      <FormatSelector
        platform="instagram"
        value="story"
        availableFormats={["feed", "carousel", "story"]}
        publishableFormats={["feed", "carousel", "story"]}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    const story = screen.getByRole("radio", { name: "Story" });
    expect(story).toBeChecked();
    expect(screen.queryByText("Publishing soon")).not.toBeInTheDocument();
  });
});
