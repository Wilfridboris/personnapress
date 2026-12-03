import { createRef } from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ArrowRight, Info } from "lucide-react";
import { Button } from "@/components/ui/Button";

describe("Button", () => {
  describe("variants", () => {
    it("defaults to primary: ink fill, white text and the hard shadow", () => {
      render(<Button>Save</Button>);
      const btn = screen.getByRole("button", { name: "Save" });
      expect(btn).toHaveClass("bg-ink", "text-white", "shadow-brutal");
      expect(btn).toHaveClass("hover:bg-white", "hover:text-ink");
      expect(btn).toHaveClass("active:translate-x-0.5", "active:translate-y-0.5");
    });

    it("secondary has an ink border and inverts on hover", () => {
      render(<Button variant="secondary">Cancel</Button>);
      const btn = screen.getByRole("button", { name: "Cancel" });
      expect(btn).toHaveClass("border-ink", "text-ink", "hover:bg-ink", "hover:text-white");
      expect(btn).not.toHaveClass("shadow-brutal");
    });

    it("danger uses the danger token with white text", () => {
      render(<Button variant="danger">Delete</Button>);
      expect(screen.getByRole("button", { name: "Delete" })).toHaveClass("bg-danger", "text-white");
    });

    it("quiet has no visible border and underlines on hover", () => {
      render(<Button variant="quiet">Disconnect</Button>);
      const btn = screen.getByRole("button", { name: "Disconnect" });
      expect(btn).toHaveClass("border-transparent", "text-ink", "hover:underline");
      expect(btn).not.toHaveClass("shadow-brutal");
    });

    it("carries no ring focus utilities (focus comes from the global outline)", () => {
      render(<Button>Save</Button>);
      expect(screen.getByRole("button").className).not.toMatch(/focus-visible:ring|focus-visible:outline-none/);
    });
  });

  describe("sizes", () => {
    it("md is the default: 44px below md, 40px from md up, 20px padding", () => {
      render(<Button>Go</Button>);
      expect(screen.getByRole("button")).toHaveClass("min-h-11", "md:min-h-10", "px-5");
    });

    it("sm is 44px below md and 32px from md up", () => {
      render(<Button size="sm">Go</Button>);
      expect(screen.getByRole("button")).toHaveClass("min-h-11", "md:min-h-8");
    });

    it("lg is 48px at every breakpoint", () => {
      render(<Button size="lg">Go</Button>);
      const btn = screen.getByRole("button");
      expect(btn).toHaveClass("min-h-12");
      expect(btn.className).not.toMatch(/md:min-h/);
    });
  });

  it("fullWidth makes the button span its container", () => {
    render(<Button fullWidth>Continue</Button>);
    expect(screen.getByRole("button")).toHaveClass("w-full");
  });

  it("caller className wins over the built-in classes", () => {
    render(<Button className="px-3 min-h-[44px]">Go</Button>);
    const btn = screen.getByRole("button");
    expect(btn).toHaveClass("px-3", "min-h-[44px]");
    expect(btn).not.toHaveClass("px-5");
    expect(btn).not.toHaveClass("min-h-11");
  });

  it("forwards ref to the rendered button", () => {
    const ref = createRef<HTMLButtonElement>();
    render(<Button ref={ref}>Go</Button>);
    expect(ref.current).toBeInstanceOf(HTMLButtonElement);
  });

  it("forwards ref to the rendered link", () => {
    const ref = createRef<HTMLAnchorElement>();
    render(<Button ref={ref} href="/campaigns/new">New Campaign</Button>);
    expect(ref.current).toBeInstanceOf(HTMLAnchorElement);
  });

  it("passes through type, data-* and aria-* attributes", () => {
    render(
      <Button type="submit" data-action="remove" aria-label="Remove post" aria-expanded={false}>
        Remove
      </Button>
    );
    const btn = screen.getByRole("button", { name: "Remove post" });
    expect(btn).toHaveAttribute("type", "submit");
    expect(btn).toHaveAttribute("data-action", "remove");
    expect(btn).toHaveAttribute("aria-expanded", "false");
  });

  describe("loading", () => {
    it("shows Loader2 and the loading label, sets aria-busy and ignores clicks without the disabled attribute", () => {
      const onClick = vi.fn();
      render(
        <Button loading loadingLabel="Approving" onClick={onClick}>
          Approve
        </Button>
      );
      const btn = screen.getByRole("button", { name: "Approving" });
      expect(btn).toHaveAttribute("aria-busy", "true");
      expect(btn).toHaveAttribute("aria-disabled", "true");
      expect(btn).not.toHaveAttribute("disabled");
      const spinner = btn.querySelector("svg.animate-spin");
      expect(spinner).not.toBeNull();
      const visible = spinner!.parentElement!;
      expect(visible).toHaveTextContent("Approving");
      expect(visible).not.toHaveAttribute("aria-hidden");
      expect(visible).not.toHaveClass("invisible");
      const idle = btn.querySelector(".col-start-1.row-start-1")!;
      expect(idle).toHaveTextContent("Approve");
      expect(idle).toHaveAttribute("aria-hidden", "true");
      expect(idle).toHaveClass("invisible");
      fireEvent.click(btn);
      expect(onClick).not.toHaveBeenCalled();
    });

    it("keeps focus while loading", () => {
      render(<Button loading loadingLabel="Saving">Save</Button>);
      const btn = screen.getByRole("button");
      btn.focus();
      expect(btn).toHaveFocus();
    });

    it("stacks label and loadingLabel in one grid cell so width does not change", () => {
      const { rerender } = render(<Button loadingLabel="Approving">Approve</Button>);
      const btn = screen.getByRole("button", { name: "Approve" });
      const layers = btn.querySelectorAll(".col-start-1.row-start-1");
      expect(layers).toHaveLength(2);
      expect(layers[0]).not.toHaveClass("invisible");
      expect(layers[1]).toHaveClass("invisible");
      expect(layers[1]).toHaveAttribute("aria-hidden", "true");

      rerender(<Button loading loadingLabel="Approving">Approve</Button>);
      const loadingLayers = screen.getByRole("button").querySelectorAll(".col-start-1.row-start-1");
      expect(loadingLayers[0]).toHaveClass("invisible");
      expect(loadingLayers[1]).not.toHaveClass("invisible");
    });

    it("falls back to the label when no loadingLabel is given", () => {
      render(<Button loading>Save</Button>);
      expect(screen.getByRole("button", { name: "Save" })).toHaveAttribute("aria-busy", "true");
    });

    it("blocks form submission while loading", () => {
      const onSubmit = vi.fn((e: { preventDefault: () => void }) => e.preventDefault());
      render(
        <form onSubmit={onSubmit}>
          <Button type="submit" loading loadingLabel="Saving">
            Save
          </Button>
        </form>
      );
      fireEvent.click(screen.getByRole("button"));
      expect(onSubmit).not.toHaveBeenCalled();
    });

    it("drops hover inversion while loading", () => {
      render(<Button loading>Save</Button>);
      expect(screen.getByRole("button").className).not.toMatch(/hover:/);
    });
  });

  describe("disabledReason", () => {
    it("stays focusable, sets aria-disabled and describes itself with the visible reason", () => {
      const onClick = vi.fn();
      render(
        <Button disabledReason="Connect a platform first" onClick={onClick}>
          Publish
        </Button>
      );
      const btn = screen.getByRole("button", { name: "Publish" });
      expect(btn).toHaveAttribute("aria-disabled", "true");
      expect(btn).not.toHaveAttribute("disabled");
      btn.focus();
      expect(btn).toHaveFocus();
      expect(btn).toHaveAccessibleDescription("Connect a platform first");
      expect(screen.getByText("Connect a platform first")).toHaveClass("text-graphite");
      fireEvent.click(btn);
      expect(onClick).not.toHaveBeenCalled();
    });

    it("keeps caller aria-describedby ids and appends the reason id", () => {
      render(
        <>
          <p id="hint">Hint text</p>
          <Button aria-describedby="hint" disabledReason="Connect a platform first">
            Publish
          </Button>
        </>
      );
      const btn = screen.getByRole("button");
      const ids = btn.getAttribute("aria-describedby")!.split(" ");
      expect(ids[0]).toBe("hint");
      expect(ids).toHaveLength(2);
      expect(document.getElementById(ids[1])).toHaveTextContent("Connect a platform first");
    });

    it("is dimmed with no shadow and no hover inversion", () => {
      render(<Button disabledReason="Not yet">Publish</Button>);
      const btn = screen.getByRole("button");
      expect(btn).toHaveClass("opacity-40");
      expect(btn).not.toHaveClass("shadow-brutal");
      expect(btn.className).not.toMatch(/hover:/);
    });

    it("does not bubble an ignored click to ancestors", () => {
      const parentClick = vi.fn();
      render(
        <div onClick={parentClick}>
          <Button disabledReason="Not yet">Publish</Button>
        </div>
      );
      fireEvent.click(screen.getByRole("button"));
      expect(parentClick).not.toHaveBeenCalled();
    });

    it("treats a whitespace-only reason as no reason", () => {
      const onClick = vi.fn();
      const { container } = render(
        <Button disabledReason="   " onClick={onClick}>
          Publish
        </Button>
      );
      const btn = screen.getByRole("button");
      expect(btn).not.toHaveAttribute("aria-disabled");
      expect(btn).not.toHaveAttribute("aria-describedby");
      expect(container.firstElementChild).toBe(btn);
      fireEvent.click(btn);
      expect(onClick).toHaveBeenCalledTimes(1);
    });

    it("keeps keyboard focus on the button when the reason appears and goes away", () => {
      const { rerender } = render(<Button>Publish</Button>);
      screen.getByRole("button", { name: "Publish" }).focus();

      rerender(<Button disabledReason="Connect a platform first">Publish</Button>);
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Publish" }));

      rerender(<Button>Publish</Button>);
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Publish" }));
    });

    it("does not steal focus when the reason toggles on an unfocused button", () => {
      const { rerender } = render(
        <>
          <input aria-label="Other" />
          <Button>Publish</Button>
        </>
      );
      const other = screen.getByRole("textbox", { name: "Other" });
      other.focus();
      rerender(
        <>
          <input aria-label="Other" />
          <Button disabledReason="Not yet">Publish</Button>
        </>
      );
      expect(document.activeElement).toBe(other);
    });

    it("renders no wrapper when there is no reason", () => {
      const { container } = render(<Button>Publish</Button>);
      expect(container.firstElementChild?.tagName).toBe("BUTTON");
    });

    it("wrapper spans the width when fullWidth is set", () => {
      const { container } = render(
        <Button fullWidth disabledReason="Not yet">
          Publish
        </Button>
      );
      expect(container.firstElementChild).toHaveClass("w-full");
    });
  });

  describe("href", () => {
    it("renders a link with the same variant classes", () => {
      render(<Button href="/campaigns/new">New Campaign</Button>);
      const link = screen.getByRole("link", { name: "New Campaign" });
      expect(link).toHaveAttribute("href", "/campaigns/new");
      expect(link).toHaveClass("bg-ink", "text-white", "shadow-brutal");
    });

    it("keeps href but blocks navigation when inert", () => {
      const onClick = vi.fn();
      render(
        <Button href="/campaigns/new" disabledReason="Pick a client first" onClick={onClick}>
          New Campaign
        </Button>
      );
      const link = screen.getByRole("link", { name: "New Campaign" });
      expect(link).toHaveAttribute("href", "/campaigns/new");
      expect(link).toHaveAttribute("aria-disabled", "true");
      const event = new MouseEvent("click", { bubbles: true, cancelable: true });
      link.dispatchEvent(event);
      expect(event.defaultPrevented).toBe(true);
      expect(onClick).not.toHaveBeenCalled();

      const aux = new MouseEvent("auxclick", { bubbles: true, cancelable: true, button: 1 });
      link.dispatchEvent(aux);
      expect(aux.defaultPrevented).toBe(true);
    });

    it("does not block middle click on an interactive link", () => {
      render(<Button href="/campaigns/new">New Campaign</Button>);
      const aux = new MouseEvent("auxclick", { bubbles: true, cancelable: true, button: 1 });
      screen.getByRole("link").dispatchEvent(aux);
      expect(aux.defaultPrevented).toBe(false);
    });

    it("does not leak button-only attributes onto the anchor", () => {
      render(
        <Button href="/x" type="button" name="go" value="1">
          Go
        </Button>
      );
      const link = screen.getByRole("link", { name: "Go" });
      expect(link.tagName).toBe("A");
      expect(link).not.toHaveAttribute("type");
      expect(link).not.toHaveAttribute("name");
      expect(link).not.toHaveAttribute("value");
    });
  });

  describe("icons", () => {
    it("accepts a Lucide component and hides it from assistive tech", () => {
      render(<Button iconEnd={ArrowRight}>Next</Button>);
      const svg = screen.getByRole("button", { name: "Next" }).querySelector("svg");
      expect(svg).toHaveAttribute("aria-hidden", "true");
      expect(svg).toHaveClass("size-4");
    });

    it("accepts an element (as passed from a Server Component) and keeps its classes", () => {
      render(<Button iconStart={<ArrowRight className="text-graphite" />}>Next</Button>);
      const svg = screen.getByRole("button", { name: "Next" }).querySelector("svg");
      expect(svg).toHaveAttribute("aria-hidden", "true");
      expect(svg).toHaveClass("size-4", "text-graphite");
    });

    it("places iconStart before and iconEnd after the label", () => {
      render(
        <Button iconStart={<ArrowRight data-testid="start" />} iconEnd={<Info data-testid="end" />}>
          Label
        </Button>
      );
      const layer = screen.getByRole("button").querySelector(".col-start-1")!;
      expect(layer.firstElementChild).toHaveAttribute("data-testid", "start");
      expect(layer.lastElementChild).toHaveAttribute("data-testid", "end");
    });

    it("iconOnly is a 44x44 square named by aria-label", () => {
      render(<Button variant="quiet" iconOnly aria-label="Why is analytics unavailable?" iconStart={Info} />);
      const btn = screen.getByRole("button", { name: "Why is analytics unavailable?" });
      expect(btn).toHaveClass("size-11");
      expect(btn.className).not.toMatch(/md:min-h/);
      expect(btn.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    });

    it("iconOnly falls back to iconEnd when there is no iconStart", () => {
      render(<Button iconOnly aria-label="Next" iconEnd={ArrowRight} />);
      const svg = screen.getByRole("button", { name: "Next" }).querySelector("svg");
      expect(svg).not.toBeNull();
      expect(svg).toHaveAttribute("aria-hidden", "true");
    });

    it("quiet iconOnly gets a hover fill, other cases do not", () => {
      const { rerender } = render(<Button variant="quiet" iconOnly aria-label="Info" iconStart={Info} />);
      expect(screen.getByRole("button")).toHaveClass("hover:bg-paper-deep");
      rerender(<Button variant="quiet">Cancel</Button>);
      expect(screen.getByRole("button")).not.toHaveClass("hover:bg-paper-deep");
      rerender(<Button variant="quiet" iconOnly aria-label="Info" iconStart={Info} disabled />);
      expect(screen.getByRole("button")).not.toHaveClass("hover:bg-paper-deep");
    });

    it("iconOnly without aria-label is a type error", () => {
      // @ts-expect-error aria-label is required when iconOnly is set
      render(<Button iconOnly iconStart={Info} />);
      expect(screen.getByRole("button")).toBeInTheDocument();
    });
  });

  describe("legacy native disabled", () => {
    it("keeps the native disabled attribute, dims and drops hover inversion", () => {
      render(<Button disabled>Save</Button>);
      const btn = screen.getByRole("button");
      expect(btn).toBeDisabled();
      expect(btn).not.toHaveAttribute("aria-disabled");
      expect(btn).toHaveClass("opacity-40");
      expect(btn).not.toHaveClass("shadow-brutal");
      expect(btn.className).not.toMatch(/hover:/);
    });
  });
});
