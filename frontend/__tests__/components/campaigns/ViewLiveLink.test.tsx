import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { PublishedLine } from "@/components/campaigns/ReadyLine";

const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
const line = (storyPostedAt?: string) =>
  render(<PublishedLine at="Thu 18 Jun, 9:02 AM" permalink="https://example.com/p/1" platformName="Instagram" storyPostedAt={storyPostedAt} />);

describe("View live on a Story (Story 36-9)", () => {
  it("is there for its 24 hours and gone after them", () => {
    const fresh = line(hoursAgo(23));
    expect(screen.getByRole("link", { name: /View live/ })).toBeInTheDocument();
    fresh.unmount();
    line(hoursAgo(25));
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("Published Thu 18 Jun, 9:02 AM.")).toBeInTheDocument();
  });

  it("never breaks over two lines", () => {
    line();
    expect(screen.getByRole("link", { name: /View live/ })).toHaveClass("whitespace-nowrap");
  });

  it("stays on every other post", () => {
    line();
    expect(screen.getByRole("link", { name: /View live/ })).toBeInTheDocument();
  });
});

describe("The foot of a published post", () => {
  it("is one line, as it always was, for every platform without notes", () => {
    const { container } = render(<PublishedLine at="Thu 18 Jun, 9:02 AM" permalink="https://example.com/p/1" platformName="LinkedIn" />);
    expect(container.childElementCount).toBe(1);
    const foot = container.firstElementChild as HTMLElement;
    expect(foot.tagName).toBe("P");
    expect(foot).toHaveAttribute("class", "flex flex-wrap items-start gap-x-1.5 text-ink");
    expect([...foot.children].map((el) => el.tagName.toLowerCase())).toEqual(["svg", "span", "a"]);
  });

  it("with notes gives each its own line under it", () => {
    render(<PublishedLine at="Thu 18 Jun, 9:02 AM" notes={["Only people with the link can watch it."]} />);
    expect(screen.getByText("Only people with the link can watch it.").tagName).toBe("P");
  });
});
