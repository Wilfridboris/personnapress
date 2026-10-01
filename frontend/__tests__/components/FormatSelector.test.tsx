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
});
