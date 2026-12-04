import { describe, it, expect, vi } from "vitest";
import { act, render, screen, fireEvent } from "@testing-library/react";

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
    expect(feed).toHaveAttribute("aria-disabled", "true");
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

  it("moves focus only with arrow keys, wrapping at ends, without choosing a format", () => {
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
    const poll = screen.getByRole("radio", { name: "Poll" });
    const thread = screen.getByRole("radio", { name: "Thread" });
    feed.focus();

    // ArrowRight twice -> two radios on (thread)
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    expect(poll).toHaveFocus();
    fireEvent.keyDown(poll, { key: "ArrowRight" });
    expect(thread).toHaveFocus();

    // ArrowDown behaves like ArrowRight and wraps from the last to the first
    fireEvent.keyDown(thread, { key: "ArrowDown" });
    expect(feed).toHaveFocus();

    // ArrowLeft from the first wraps to the last
    fireEvent.keyDown(feed, { key: "ArrowLeft" });
    expect(thread).toHaveFocus();

    // ArrowUp behaves like ArrowLeft
    fireEvent.keyDown(thread, { key: "ArrowUp" });
    expect(poll).toHaveFocus();

    expect(onSelect).not.toHaveBeenCalled();
    // aria-checked follows the saved value, not focus; the tab stop follows focus.
    expect(feed).toHaveAttribute("aria-checked", "true");
    expect(poll).toHaveAttribute("aria-checked", "false");
    expect(poll).toHaveAttribute("tabindex", "0");
    expect(feed).toHaveAttribute("tabindex", "-1");
  });

  it("chooses the focused format on Enter or Space, once per key", () => {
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
    feed.focus();
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    const poll = screen.getByRole("radio", { name: "Poll" });
    // The default is prevented, so the native button click does not call onSelect again.
    expect(fireEvent.keyDown(poll, { key: "Enter" })).toBe(false);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenLastCalledWith("poll");
    expect(fireEvent.keyDown(poll, { key: " " })).toBe(false);
    expect(onSelect).toHaveBeenCalledTimes(2);
    expect(onSelect).toHaveBeenLastCalledWith("poll");
  });

  it("puts the tab stop on the saved format when the saved value changes", () => {
    const props = {
      platform: "x",
      availableFormats: ALL,
      locked: false,
      onSelect: vi.fn(),
    };
    const { rerender } = render(<FormatSelector {...props} value="feed" />);
    const feed = screen.getByRole("radio", { name: "Feed" });
    feed.focus();
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    fireEvent.keyDown(screen.getByRole("radio", { name: "Poll" }), { key: "ArrowRight" });
    expect(screen.getByRole("radio", { name: "Thread" })).toHaveAttribute("tabindex", "0");

    rerender(<FormatSelector {...props} value="poll" />);
    expect(screen.getByRole("radio", { name: "Poll" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "Thread" })).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("radio", { name: "Poll" })).toHaveAttribute("aria-checked", "true");
  });

  it("disables the choice with a hint while the post is publishing", () => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        publishing={true}
        onSelect={onSelect}
      />
    );
    const poll = screen.getByRole("radio", { name: "Poll" });
    expect(poll).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(poll);
    fireEvent.keyDown(poll, { key: "Enter" });
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByText("Format cannot change while this post is publishing.")).toBeInTheDocument();
    expect(screen.queryByText("Format cannot change after publishing.")).not.toBeInTheDocument();
  });

  it.each([
    { name: "locked", locked: true, publishing: false },
    { name: "publishing", locked: false, publishing: true },
  ])("stays focusable but never chooses when $name, and reads the reason on each format", ({ locked, publishing }) => {
    const onSelect = vi.fn();
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={locked}
        publishing={publishing}
        onSelect={onSelect}
      />
    );
    const feed = screen.getByRole("radio", { name: "Feed" });
    const poll = screen.getByRole("radio", { name: "Poll" });
    expect(feed).not.toBeDisabled();
    expect(feed).toHaveAttribute("tabindex", "0");
    expect(feed).toHaveAccessibleDescription(
      locked ? "Format cannot change after publishing." : "Format cannot change while this post is publishing."
    );
    feed.focus();
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    expect(poll).toHaveFocus();
    fireEvent.keyDown(poll, { key: "Enter" });
    fireEvent.keyDown(poll, { key: " " });
    fireEvent.click(poll);
    expect(onSelect).not.toHaveBeenCalled();
    expect(feed).toHaveAttribute("aria-checked", "true");
  });

  it("keeps focus on the chosen format while the change is pending, and reads why", () => {
    const onSelect = vi.fn();
    const props = { platform: "x", availableFormats: ALL, locked: false, onSelect };
    const { rerender } = render(<FormatSelector {...props} value="feed" />);
    const feed = screen.getByRole("radio", { name: "Feed" });
    feed.focus();
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    const poll = screen.getByRole("radio", { name: "Poll" });
    fireEvent.keyDown(poll, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith("poll");
    rerender(<FormatSelector {...props} value="feed" disabled />);
    expect(poll).toHaveFocus();
    expect(poll).toHaveAttribute("aria-disabled", "true");
    expect(poll).toHaveAccessibleDescription("Saving the format.");
    expect(screen.getByRole("radiogroup")).toHaveAccessibleDescription("Saving the format.");
  });

  it("does not choose again when the saved format is activated", () => {
    const onSelect = vi.fn();
    render(<FormatSelector platform="x" value="feed" availableFormats={ALL} locked={false} onSelect={onSelect} />);
    const feed = screen.getByRole("radio", { name: "Feed" });
    fireEvent.keyDown(feed, { key: "Enter" });
    fireEvent.click(feed);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("puts the tab stop back on the saved format when focus leaves the group", () => {
    render(
      <>
        <FormatSelector
          platform="x"
          value="feed"
          availableFormats={ALL}
          locked={false}
          onSelect={vi.fn()}
        />
        <button type="button">Outside</button>
      </>
    );
    const feed = screen.getByRole("radio", { name: "Feed" });
    const poll = screen.getByRole("radio", { name: "Poll" });
    feed.focus();
    fireEvent.keyDown(feed, { key: "ArrowRight" });
    expect(poll).toHaveAttribute("tabindex", "0");

    act(() => screen.getByRole("button", { name: "Outside" }).focus());
    expect(feed).toHaveAttribute("tabindex", "0");
    expect(poll).toHaveAttribute("tabindex", "-1");
  });

  it("keeps the tab stop on the saved format when the format list changes", () => {
    const props = { platform: "x", value: "poll" as PostFormat, locked: false, onSelect: vi.fn() };
    const { rerender } = render(<FormatSelector {...props} availableFormats={ALL} />);
    expect(screen.getByRole("radio", { name: "Poll" })).toHaveAttribute("tabindex", "0");

    rerender(<FormatSelector {...props} availableFormats={["thread", "feed", "poll", "multi_image"]} />);
    expect(screen.getByRole("radio", { name: "Poll" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "Thread" })).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("radio", { name: "Feed" })).toHaveAttribute("tabindex", "-1");
  });

  it("gives a radio the tab stop when it is focused by click or programmatically", () => {
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    const feed = screen.getByRole("radio", { name: "Feed" });
    const poll = screen.getByRole("radio", { name: "Poll" });
    const thread = screen.getByRole("radio", { name: "Thread" });

    act(() => thread.focus());
    expect(thread).toHaveAttribute("tabindex", "0");
    expect(feed).toHaveAttribute("tabindex", "-1");

    fireEvent.focus(poll);
    fireEvent.click(poll);
    expect(poll).toHaveAttribute("tabindex", "0");
    expect(thread).toHaveAttribute("tabindex", "-1");
  });

  it("describes the group with the keyboard instruction when enabled", () => {
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={false}
        onSelect={vi.fn()}
      />
    );
    const instruction = screen.getByText(
      "Use the arrow keys to move between formats, then press Enter or Space to choose."
    );
    expect(screen.getByRole("radiogroup")).toHaveAttribute(
      "aria-describedby",
      expect.stringContaining(instruction.id)
    );
  });

  it.each([
    { name: "locked", locked: true, publishing: false, hint: "Format cannot change after publishing." },
    {
      name: "publishing",
      locked: false,
      publishing: true,
      hint: "Format cannot change while this post is publishing.",
    },
  ])("describes the group with the $name hint and drops the instruction", ({ locked, publishing, hint }) => {
    render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={locked}
        publishing={publishing}
        onSelect={vi.fn()}
      />
    );
    const hintEl = screen.getByText(hint);
    const group = screen.getByRole("radiogroup");
    expect(group).toHaveAttribute("aria-describedby", hintEl.id);
    expect(group).toHaveAccessibleDescription(hint);
    expect(
      screen.queryByText("Use the arrow keys to move between formats, then press Enter or Space to choose.")
    ).not.toBeInTheDocument();
  });

  it.each([
    { locked: true, publishing: false },
    { locked: false, publishing: true },
  ])("contains no em-dashes, double-dashes, or exclamation marks in copy (%o)", ({ locked, publishing }) => {
    const { container } = render(
      <FormatSelector
        platform="x"
        value="feed"
        availableFormats={ALL}
        locked={locked}
        publishing={publishing}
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
