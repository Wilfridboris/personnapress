import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";

describe("PullRequestLink", () => {
  it("renders an external link for an https URL", () => {
    render(<PullRequestLink href="https://github.com/acme/blog/pull/7" />);
    const link = screen.getByRole("link", { name: /Pull request open/ });
    expect(link).toHaveAttribute("href", "https://github.com/acme/blog/pull/7");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link).toHaveTextContent("(opens in a new tab)");
  });

  it("renders for an http URL", () => {
    render(<PullRequestLink href="http://github.example/pull/1" />);
    expect(screen.getByRole("link", { name: /Pull request open/ })).toBeInTheDocument();
  });

  it.each(["javascript:alert(1)", "data:text/html,hi", "/relative/pull/1", "not a url", ""])(
    "renders nothing for %j",
    (href) => {
      const { container } = render(<PullRequestLink href={href} />);
      expect(container).toBeEmptyDOMElement();
    },
  );
});
