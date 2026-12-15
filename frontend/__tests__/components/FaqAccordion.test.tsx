import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FaqAccordion } from "@/app/_components/FaqAccordion";

const ITEMS = [
  { question: "First question?", answer: "First answer." },
  { question: "Second question?", answer: "Second answer." },
];

function panelFor(button: HTMLElement): HTMLElement {
  return document.getElementById(button.getAttribute("aria-controls")!) as HTMLElement;
}

describe("FaqAccordion", () => {
  it("keeps every answer in the HTML, hidden until found while closed", () => {
    render(<FaqAccordion items={ITEMS} />);
    const button = screen.getByRole("button", { name: "First question?" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    const panel = panelFor(button);
    expect(panel).toHaveTextContent("First answer.");
    expect(panel).toHaveAttribute("hidden", "until-found");
  });

  it("shows the panel on click and marks the button expanded", () => {
    render(<FaqAccordion items={ITEMS} />);
    const button = screen.getByRole("button", { name: "First question?" });
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(panelFor(button)).not.toHaveAttribute("hidden");
    expect(panelFor(screen.getByRole("button", { name: "Second question?" }))).toHaveAttribute("hidden", "until-found");
  });

  it("opens a panel when find-in-page matches its text", () => {
    render(<FaqAccordion items={ITEMS} />);
    const button = screen.getByRole("button", { name: "Second question?" });
    fireEvent(panelFor(button), new Event("beforematch"));
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(panelFor(button)).not.toHaveAttribute("hidden");
  });

  it("gives panels unique ids across two accordions on one page", () => {
    const { container } = render(
      <>
        <FaqAccordion items={ITEMS} />
        <FaqAccordion items={ITEMS} />
      </>,
    );
    const ids = [...container.querySelectorAll("button[aria-controls]")].map((b) => b.getAttribute("aria-controls"));
    expect(ids).toHaveLength(4);
    expect(new Set(ids).size).toBe(4);
    for (const id of ids) expect(container.querySelector(`[id="${id}"]`)).not.toBeNull();
  });
});
