import { fireEvent, render, screen, within } from "@testing-library/react";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let pathname = "/";

vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { PublicHeader } from "@/components/marketing/PublicHeader";

function menuButton() {
  return screen.getByRole("button", { name: /navigation menu/i });
}

function mobileNav() {
  return document.getElementById("mobile-nav") as HTMLElement;
}

beforeEach(() => {
  pathname = "/";
});

describe("PublicHeader", () => {
  it("links Pricing to the full page and the other sections to homepage anchors", () => {
    render(<PublicHeader />);
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    expect(within(nav).getByRole("link", { name: "Pricing" })).toHaveAttribute("href", "/pricing");
    expect(within(nav).getByRole("link", { name: "How it works" })).toHaveAttribute("href", "/#how-it-works");
    expect(within(nav).getByRole("link", { name: "Features" })).toHaveAttribute("href", "/#features");
    expect(within(nav).getByRole("link", { name: "FAQ" })).toHaveAttribute("href", "/#faq");
  });

  it("opens the menu and closes it when a link is clicked", () => {
    render(<PublicHeader />);
    fireEvent.click(menuButton());
    expect(menuButton()).toHaveAttribute("aria-expanded", "true");
    expect(mobileNav()).toHaveAttribute("aria-hidden", "false");

    fireEvent.click(within(mobileNav()).getByRole("link", { name: "Features", hidden: true }));
    expect(menuButton()).toHaveAttribute("aria-expanded", "false");
    expect(mobileNav()).toHaveAttribute("aria-hidden", "true");
  });

  it("closes the menu on Escape", () => {
    render(<PublicHeader />);
    fireEvent.click(menuButton());
    expect(menuButton()).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(menuButton()).toHaveAttribute("aria-expanded", "false");
  });

  it("does not reopen after navigating away and back", () => {
    const { rerender } = render(<PublicHeader />);
    fireEvent.click(menuButton());
    expect(menuButton()).toHaveAttribute("aria-expanded", "true");

    pathname = "/blog";
    rerender(<PublicHeader />);
    expect(menuButton()).toHaveAttribute("aria-expanded", "false");

    pathname = "/";
    rerender(<PublicHeader />);
    expect(menuButton()).toHaveAttribute("aria-expanded", "false");
  });
});
