import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { ClientCard } from "@/components/clients/ClientCard";
import type { ClientListItem } from "@/lib/types";

function client(overrides: Partial<ClientListItem> = {}): ClientListItem {
  return {
    id: "c1",
    name: "Acme",
    website_url: "https://acme.example",
    brand_voice_profile_status: "ready",
    campaign_count: 3,
    ...overrides,
  };
}

describe("ClientCard", () => {
  it("is an interactive card opened by one title link inside an h2", () => {
    const { container } = render(<ClientCard client={client()} />);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAccessibleName("Acme");
    expect(links[0]).toHaveAttribute("href", "/clients/c1");
    expect(screen.getByRole("heading", { level: 2, name: "Acme" })).toBeInTheDocument();
    const card = container.querySelector("article")!;
    expect(card).not.toHaveAttribute("role");
    expect(card).toHaveClass("relative");
    expect(card.innerHTML).not.toMatch(/\[#[0-9A-Fa-f]{6}\]/);
  });

  it("puts the voice profile line in a status region so a finished analysis is announced", () => {
    render(<ClientCard client={client({ brand_voice_profile_status: "analyzing" })} />);
    expect(screen.getByRole("status")).toHaveTextContent(/analyzing/i);
  });
});
