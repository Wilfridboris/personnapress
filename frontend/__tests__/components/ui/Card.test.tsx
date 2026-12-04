import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Card, CardLink } from "@/components/ui/Card";
import * as kit from "@/components/ui";

describe("Card", () => {
  it("is exported from the kit with CardLink", () => {
    expect(kit.Card).toBe(Card);
    expect(kit.CardLink).toBe(CardLink);
  });

  it("renders as the requested element with md padding and the default tone", () => {
    const { container } = render(
      <ul>
        <Card as="li">Item</Card>
      </ul>
    );
    const li = container.querySelector("li")!;
    expect(li).toHaveTextContent("Item");
    expect(li).toHaveClass("bg-white", "border", "border-border", "p-4", "rounded-none", "relative");
  });

  it("maps padding sm, md, lg to 12, 16, 24px", () => {
    const { rerender, container } = render(<Card padding="sm">x</Card>);
    expect(container.firstChild).toHaveClass("p-3");
    rerender(<Card padding="lg">x</Card>);
    expect(container.firstChild).toHaveClass("p-6");
  });

  it("maps each tone", () => {
    const { rerender, container } = render(<Card tone="sunken">x</Card>);
    const el = () => container.firstChild as HTMLElement;
    expect(el()).toHaveClass("bg-paper-deep");
    expect(el().className).not.toMatch(/shadow/);
    rerender(<Card tone="moving">x</Card>);
    expect(el()).toHaveClass("border-dashed", "border-ink");
    rerender(<Card tone="problem">x</Card>);
    expect(el()).toHaveClass("border-danger");
    rerender(<Card tone="active">x</Card>);
    expect(el()).toHaveClass("bg-highlighter", "border-ink", "shadow-brutal");
  });

  it("a non-interactive card has no hover shadow and passes through attributes", () => {
    render(
      <Card role="group" aria-label="X post" data-card-id="c1" tabIndex={-1}>
        body
      </Card>
    );
    const card = screen.getByRole("group", { name: "X post" });
    expect(card).toHaveAttribute("data-card-id", "c1");
    expect(card).toHaveAttribute("tabindex", "-1");
    expect(card.className).not.toMatch(/hover:shadow|focus-within:shadow/);
  });

  it("an interactive card has one stretched title link as its only accessible name", () => {
    render(
      <Card as="article" interactive>
        <h3>
          <CardLink href="/clients/c1">Acme</CardLink>
        </h3>
        <p>acme.example and 12 Campaigns</p>
      </Card>
    );
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAccessibleName("Acme");
    expect(links[0]).toHaveAttribute("href", "/clients/c1");
    // Stretched over the card: the link's pseudo-element covers the relative card.
    expect(links[0]).toHaveClass("after:absolute", "after:inset-0");
    const card = links[0].closest("article")!;
    expect(card).toHaveClass("relative");
    expect(card).not.toHaveAttribute("role");
    expect(card).not.toHaveAttribute("aria-label");
  });

  it("an interactive card shows the hard shadow on hover and on keyboard focus within", () => {
    render(
      <Card interactive>
        <CardLink href="/x">Title</CardLink>
      </Card>
    );
    const card = screen.getByRole("link", { name: "Title" }).parentElement!;
    expect(card).toHaveClass(
      "hover:shadow-[4px_4px_0px_0px_var(--color-ink)]",
      "focus-within:shadow-[4px_4px_0px_0px_var(--color-ink)]"
    );
    const link = screen.getByRole("link", { name: "Title" });
    link.focus();
    expect(card.matches(":focus-within")).toBe(true);
  });

  it("moves the CardLink's keyboard focus outline onto the card", () => {
    render(
      <Card interactive>
        <CardLink href="/x">Title</CardLink>
      </Card>
    );
    const link = screen.getByRole("link", { name: "Title" });
    expect(link).toHaveClass("focus-visible:outline-none!");
    expect(link.parentElement).toHaveClass(
      "has-[[data-card-link]:focus-visible]:outline-2",
      "has-[[data-card-link]:focus-visible]:outline-offset-2",
      "has-[[data-card-link]:focus-visible]:outline-ink"
    );
  });

  it("keeps a CardLink inside a non-interactive card: the card is always positioned", () => {
    render(
      <Card>
        <CardLink href="/x">Title</CardLink>
      </Card>
    );
    const card = screen.getByRole("link", { name: "Title" }).parentElement!;
    expect(card).toHaveClass("relative");
    expect(card.className).not.toMatch(/hover:shadow/);
  });

  it("an interactive sunken card stays flat (kit: sunken has no shadow) but shows focus", () => {
    render(
      <Card interactive tone="sunken">
        <CardLink href="/x">Title</CardLink>
      </Card>
    );
    const card = screen.getByRole("link", { name: "Title" }).parentElement!;
    expect(card).toHaveClass("bg-paper-deep", "relative", "has-[[data-card-link]:focus-visible]:outline-2");
    expect(card.className).not.toMatch(/shadow/);
  });

  it("nested controls raised above the stretched link still work", () => {
    const onClick = vi.fn();
    render(
      <Card interactive>
        <CardLink href="/x">Title</CardLink>
        <button type="button" className="relative z-10" onClick={onClick}>
          Remove
        </button>
      </Card>
    );
    const button = screen.getByRole("button", { name: "Remove" });
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("links the description through aria-describedby and runs onClick", () => {
    const onClick = vi.fn();
    render(
      <Card interactive>
        <CardLink href="/a" aria-describedby="d" onClick={onClick}>
          Title
        </CardLink>
        <p id="d">What it does.</p>
      </Card>
    );
    const link = screen.getByRole("link", { name: "Title" });
    expect(link).toHaveAccessibleDescription("What it does.");
    fireEvent.click(link);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("has a disabled form: still a focusable link, aria-disabled, no href", () => {
    const onClick = vi.fn();
    render(
      <Card>
        <CardLink href="/a" disabled aria-describedby="r" onClick={onClick}>
          Title
        </CardLink>
        <p id="r">Not available this month.</p>
      </Card>
    );
    const link = screen.getByRole("link", { name: "Title" });
    expect(link).toHaveAttribute("aria-disabled", "true");
    expect(link).not.toHaveAttribute("href");
    expect(link.tabIndex).toBe(0);
    expect(link).toHaveAccessibleDescription("Not available this month.");
    link.focus();
    expect(link).toHaveFocus();
    fireEvent.click(link);
    expect(onClick).not.toHaveBeenCalled();
  });
});
