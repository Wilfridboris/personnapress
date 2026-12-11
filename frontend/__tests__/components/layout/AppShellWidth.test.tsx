/** The Campaign page is 1080px wide at lg; every other page keeps max-w-5xl (Kit 6.1). */
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let pathname = "/campaigns/abc-123";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/sidebar", () => ({ Sidebar: () => null }));
vi.mock("@/components/layout/MobileTopBar", () => ({ MobileTopBar: () => null }));
vi.mock("@/components/layout/MobileDrawer", () => ({ MobileDrawer: () => null }));
vi.mock("@/components/layout/TrialNudgeToast", () => ({ TrialNudgeToast: () => null }));
vi.mock("@/components/layout/TrialBanner", () => ({ TrialBanner: () => null }));
vi.mock("@/components/common/UpgradePromptModal", () => ({ UpgradePromptModal: () => null }));
vi.mock("@/components/create/CreateDialog", () => ({ CreateDialog: () => null }));
vi.mock("@/lib/api", () => ({
  clientsApi: { list: vi.fn().mockResolvedValue({ clients: [], plan_at_limit: false, plan_tier: "free", client_limit: 1 }) },
  subscriptionsApi: { getStatus: vi.fn().mockResolvedValue({ status: "active" }) },
}));

import { AppShell, contentWidthClass } from "@/components/layout/AppShell";

const WIDE = "lg:max-w-[calc(1080px+6rem)]";

function contentBox() {
  const qc = new QueryClient();
  render(
    <QueryClientProvider client={qc}>
      <AppShell>
        <p>content</p>
      </AppShell>
    </QueryClientProvider>,
  );
  return screen.getByText("content").parentElement!;
}

describe("AppShell content width", () => {
  it("gives a Campaign page 1080px of content at lg", () => {
    pathname = "/campaigns/abc-123";
    const box = contentBox();
    expect(box).toHaveClass("max-w-5xl", WIDE, "lg:px-12");
  });

  it("keeps max-w-5xl on other pages", () => {
    pathname = "/campaigns";
    expect(contentBox()).not.toHaveClass(WIDE);
  });

  it.each(["/campaigns/new", "/campaigns", "/campaigns/abc/edit", "/dashboard", "/blog/abc"])(
    "keeps max-w-5xl on %s",
    (path) => {
      expect(contentWidthClass(path)).toBe("max-w-5xl");
    },
  );

  it("widens only /campaigns/{id}", () => {
    expect(contentWidthClass("/campaigns/0b9f2c1e-1111-2222-3333-444455556666")).toContain(WIDE);
  });
});
