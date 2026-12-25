import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import LoginPage from "@/app/(auth)/login/page";
import { QueryWrapper } from "./queryWrapper";
import RegisterPage from "@/app/(auth)/register/page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/headers", () => ({ cookies: async () => ({ has: () => false }) }));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/lib/api", () => ({ fetchAPI: vi.fn(), APIError: class extends Error {} }));

describe("auth pages lead with the PersonPress lockup", () => {
  it("names the login h1 PersonPress", async () => {
    render(await LoginPage({ searchParams: Promise.resolve({}) }), { wrapper: QueryWrapper });
    const h1 = screen.getByRole("heading", { level: 1, name: "PersonPress" });
    expect(h1.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("names the register h1 PersonPress", async () => {
    render(await RegisterPage({ searchParams: Promise.resolve({}) }));
    expect(screen.getByRole("heading", { level: 1, name: "PersonPress" })).toBeInTheDocument();
  });
});
