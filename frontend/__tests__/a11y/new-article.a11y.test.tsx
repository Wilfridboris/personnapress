import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/articles/new",
  redirect: vi.fn(),
}));
// The route's server page only checks the session cookie.
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "session" ? { value: "session-token" } : undefined) }),
}));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: unknown) => unknown) =>
    selector({ activeClientId: "c1", clients: [{ id: "c1", name: "Acme" }], isInitialized: true }),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  subscriptionsApi: { getMe: vi.fn().mockResolvedValue({ status: "active" }) },
}));

import NewArticlePage from "@/app/(app)/articles/new/page";
import { AppMain } from "@/components/layout/AppShell";

describe("New article a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("as it opens, and with the title missing", async () => {
    const page = await NewArticlePage();
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <AppMain>{page}</AppMain>
      </QueryClientProvider>,
    );
    await expectNoSeriousViolations(container);
    fireEvent.click(screen.getByRole("button", { name: "Start writing" }));
    expect(screen.getByText("Give the article a title.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });
});
