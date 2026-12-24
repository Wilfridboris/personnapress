import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import LoginPage from "@/app/(auth)/login/page";
import { QueryWrapper } from "./queryWrapper";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/lib/api", () => ({ fetchAPI: vi.fn(), APIError: class extends Error {} }));

describe("LoginPage", () => {
  it("shows the deleted notice with ?deleted=1", async () => {
    render(await LoginPage({ searchParams: Promise.resolve({ deleted: "1" }) }), { wrapper: QueryWrapper });
    expect(screen.getByRole("status")).toHaveTextContent("Your account is deleted.");
  });

  it("shows no notice without the parameter", async () => {
    render(await LoginPage({ searchParams: Promise.resolve({}) }), { wrapper: QueryWrapper });
    expect(screen.queryByText("Your account is deleted.")).not.toBeInTheDocument();
  });
});
