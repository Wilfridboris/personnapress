import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MediaThumb, mediaThumbAlt } from "@/components/ui/MediaThumb";

const thumb = (container: HTMLElement) => container.querySelector("[data-media-thumb]") as HTMLElement;

describe("MediaThumb (kit 4.14)", () => {
  it("draws a square object-cover image with a 1px ink border and no radius, in four sizes", () => {
    const sizes = { xs: "size-8", sm: "size-12", md: "size-24", lg: "size-40" } as const;
    for (const [size, cls] of Object.entries(sizes)) {
      const { container, unmount } = render(
        <MediaThumb kind="image" src="https://cdn/a.png" alt="Spring banner" index={1} total={1} size={size as keyof typeof sizes} />,
      );
      const el = thumb(container);
      expect(el).toHaveClass(cls, "border", "border-ink", "rounded-none");
      expect(screen.getByRole("img", { name: "Spring banner" })).toHaveClass("object-cover");
      unmount();
    }
  });

  it("uses the alt text, empty alt only with a visible label, otherwise the position", () => {
    expect(mediaThumbAlt({ kind: "image", alt: " Spring banner ", index: 3, total: 5 })).toBe("Spring banner");
    expect(mediaThumbAlt({ kind: "image", alt: null, index: 3, total: 5, labelled: true })).toBe("");
    expect(mediaThumbAlt({ kind: "image", alt: "", index: 3, total: 5 })).toBe("Image 3 of 5, no alt text");
    render(<MediaThumb kind="image" src="https://cdn/a.png" index={3} total={5} />);
    expect(screen.getByRole("img", { name: "Image 3 of 5, no alt text" })).toBeInTheDocument();
  });

  it("marks the featured image with a highlighter tab", () => {
    render(<MediaThumb kind="image" src="https://cdn/a.png" alt="A" index={1} total={1} featured />);
    const tab = screen.getByText("Featured");
    expect(tab).toHaveClass("bg-highlighter", "left-0", "top-0");
  });

  it("draws a video as a neutral tile with Play and its duration on an ink strip, never a loaded video", () => {
    const { container } = render(
      <MediaThumb kind="video" src="https://cdn/v.mp4" alt="launch.mp4" index={2} total={2} durationSeconds={24} />,
    );
    expect(container.querySelector("video")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByRole("img", { name: "launch.mp4" })).toBeInTheDocument();
    expect(container.querySelector(".lucide-play")).not.toBeNull();
    expect(screen.getByText("0:24")).toHaveClass("bg-ink", "text-white");
  });

  it("shows the upload percent with a bar along the bottom, or Uploading when unknown, with a dashed border", () => {
    const { container, rerender } = render(
      <MediaThumb kind="video" alt="v.mp4" index={1} total={1} state="uploading" progress={42} />,
    );
    expect(thumb(container)).toHaveClass("border-dashed");
    expect(screen.getByText("42%")).toBeInTheDocument();
    expect(container.querySelector('[style*="width: 42%"]')).not.toBeNull();
    rerender(<MediaThumb kind="image" alt="a.png" index={1} total={1} state="uploading" />);
    expect(screen.getByText("Uploading")).toBeInTheDocument();
    // An image has no percent: no bar, only the text.
    expect(container.querySelector("[data-upload-bar]")).toBeNull();
  });

  it("shows Processing with a dashed border", () => {
    const { container } = render(<MediaThumb kind="video" alt="v.mp4" index={1} total={1} state="processing" />);
    expect(thumb(container)).toHaveClass("border-dashed");
    expect(screen.getByText("Processing")).toBeInTheDocument();
  });

  it("shows a failed upload with a danger border, CircleAlert and Retry on the thumb", () => {
    const onRetry = vi.fn();
    const { container } = render(
      <MediaThumb kind="image" alt="big.png" index={1} total={1} state="failed" onRetry={onRetry} />,
    );
    expect(thumb(container)).toHaveClass("border-danger");
    expect(container.querySelector(".lucide-circle-alert")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry big.png" }));
    expect(onRetry).toHaveBeenCalled();
  });

  it("shows Expired", () => {
    render(<MediaThumb kind="video" alt="old.mp4" index={1} total={1} state="expired" />);
    expect(screen.getByText("Expired")).toBeInTheDocument();
  });
});
