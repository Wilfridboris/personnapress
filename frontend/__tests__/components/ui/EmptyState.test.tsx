import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Newspaper } from "lucide-react";
import { EmptyState } from "@/components/ui/EmptyState";
import * as kit from "@/components/ui";

describe("EmptyState", () => {
  it("is exported from the kit", () => {
    expect(kit.EmptyState).toBe(EmptyState);
  });

  it("page variant: dashed box, centred, title as an h2, body and one primary action", () => {
    render(
      <EmptyState
        icon={Newspaper}
        title="No articles yet."
        body="Articles come from Campaigns with a blog part."
        action={{ href: "/campaigns/new?type=blog_full", children: "New article" }}
      />
    );
    const heading = screen.getByRole("heading", { level: 2, name: "No articles yet." });
    expect(heading).toHaveClass("font-display");
    const box = heading.closest("[data-empty-state]")!;
    expect(box).toHaveAttribute("data-empty-state", "page");
    expect(box).toHaveClass("border", "border-dashed", "border-border", "p-12", "text-center", "items-center");
    expect(screen.getByText("Articles come from Campaigns with a blog part.")).toHaveClass("text-graphite");
    const link = screen.getByRole("link", { name: "New article" });
    expect(link).toHaveAttribute("href", "/campaigns/new?type=blog_full");
    expect(link).toHaveClass("bg-ink", "shadow-brutal");
  });

  it("hides the icon from assistive tech and is not a live region", () => {
    const { container } = render(<EmptyState icon={Newspaper} title="No articles yet." />);
    const icon = container.querySelector("svg")!;
    expect(icon).toHaveAttribute("aria-hidden", "true");
    const box = container.querySelector("[data-empty-state]")!;
    expect(box).not.toHaveAttribute("role");
    expect(box).not.toHaveAttribute("aria-live");
    expect(container.querySelector("[aria-live], [role=status], [role=alert]")).toBeNull();
  });

  it("uses an h3 when headingLevel is 3", () => {
    render(<EmptyState title="No recordings yet." headingLevel={3} />);
    expect(screen.getByRole("heading", { level: 3, name: "No recordings yet." })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  });

  it("renders a secondary action as a secondary button", () => {
    render(
      <EmptyState
        title="No week plans yet."
        action={{ href: "/roadmap/new", children: "Plan my week" }}
        secondaryAction={{ href: "/calendar", children: "Open calendar" }}
      />
    );
    expect(screen.getByRole("link", { name: "Open calendar" })).toHaveClass("border-ink", "bg-transparent");
  });

  it("inline variant: one graphite line plus a quiet action, no heading", () => {
    const onClick = vi.fn();
    render(
      <EmptyState
        variant="inline"
        title="No posts match this filter."
        action={{ type: "button", onClick, children: "Clear filters" }}
      />
    );
    expect(screen.queryByRole("heading")).toBeNull();
    const line = screen.getByText("No posts match this filter.");
    expect(line.closest("[data-empty-state]")).toHaveAttribute("data-empty-state", "inline");
    expect(line.closest("[data-empty-state]")).toHaveClass("text-graphite");
    const button = screen.getByRole("button", { name: "Clear filters" });
    expect(button).not.toHaveClass("bg-ink");
    expect(button).toHaveClass("hover:underline");
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("inline variant joins title and body in one line", () => {
    render(<EmptyState variant="inline" title="No tokens yet." body="Create one to access your public API." />);
    expect(screen.getByText("No tokens yet. Create one to access your public API.")).toBeInTheDocument();
  });

  it("the variant decides the action style: a caller variant is ignored in both variants", () => {
    const { unmount } = render(
      <EmptyState
        title="No week plans yet."
        action={{ href: "/a", variant: "danger", children: "Primary" }}
        secondaryAction={{ href: "/b", variant: "primary", children: "Secondary" }}
      />
    );
    expect(screen.getByRole("link", { name: "Primary" })).toHaveClass("bg-ink", "shadow-brutal");
    expect(screen.getByRole("link", { name: "Primary" })).not.toHaveClass("bg-danger");
    expect(screen.getByRole("link", { name: "Secondary" })).toHaveClass("bg-transparent", "border-ink");
    expect(screen.getByRole("link", { name: "Secondary" })).not.toHaveClass("shadow-brutal");
    unmount();

    render(
      <EmptyState variant="inline" title="Nothing here." action={{ href: "/c", variant: "primary", children: "Go" }} />
    );
    expect(screen.getByRole("link", { name: "Go" })).not.toHaveClass("bg-ink");
    expect(screen.getByRole("link", { name: "Go" })).toHaveClass("hover:underline");
  });

  it("keeps caller props and classes on actions in both variants", () => {
    render(
      <>
        <EmptyState title="A." action={{ href: "/a", className: "caller-a", children: "Page action" }} />
        <EmptyState variant="inline" title="B." action={{ href: "/b", className: "caller-b", children: "Inline action" }} />
      </>
    );
    expect(screen.getByRole("link", { name: "Page action" })).toHaveClass("caller-a");
    expect(screen.getByRole("link", { name: "Inline action" })).toHaveClass("caller-b");
  });

  it("keeps the inline action at a 44px target on every breakpoint", () => {
    render(
      <EmptyState variant="inline" title="No posts match this filter." action={{ type: "button", children: "Clear filters" }} />
    );
    const button = screen.getByRole("button", { name: "Clear filters" });
    expect(button).toHaveClass("min-h-11", "md:min-h-11", "min-w-11");
    expect(button).not.toHaveClass("md:min-h-8");
  });

  it("renders children under the body in the page variant, left-aligned", () => {
    render(
      <EmptyState title="No Campaigns yet." body="Start somewhere.">
        <ul>
          <li>Choice</li>
        </ul>
      </EmptyState>
    );
    const box = screen.getByText("No Campaigns yet.").parentElement!;
    const item = screen.getByRole("listitem");
    expect(box).toContainElement(item);
    expect(item.closest("ul")!.parentElement).toHaveClass("text-left");
    expect(screen.getByText("Start somewhere.").compareDocumentPosition(item) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("renders only the children when both an action and children are given", () => {
    render(
      <EmptyState title="No Campaigns yet." action={{ href: "/x", children: "Create" }}>
        <p>Choices</p>
      </EmptyState>
    );
    expect(screen.getByText("Choices")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Create" })).not.toBeInTheDocument();
  });

  it("treats false children as none: the action shows and the padding is unchanged", () => {
    render(
      <EmptyState title="Nothing." action={{ href: "/x", children: "Create" }}>
        {false}
      </EmptyState>
    );
    expect(screen.getByRole("link", { name: "Create" })).toBeInTheDocument();
    expect(screen.getByText("Nothing.").parentElement).not.toHaveClass("max-md:px-4");
  });
});
