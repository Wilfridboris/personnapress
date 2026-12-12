import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

import PrivacyPage from "@/app/(public)/privacy/page";
import TermsPage from "@/app/(public)/terms/page";

describe("legal pages", () => {
  it.each([
    ["privacy", PrivacyPage, 5],
    ["terms", TermsPage, 1],
  ])("%s sends every export or delete link to /account#profile", (_name, Page, count) => {
    render(<Page />);
    const links = screen.getAllByRole("link", { name: "Account page" });
    expect(links).toHaveLength(count);
    for (const link of links) expect(link).toHaveAttribute("href", "/account#profile");
    expect(document.querySelector('a[href="/account"]')).toBeNull();
    expect(document.querySelector('a[href="/settings"]')).toBeNull();
  });
});
