import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/api", () => ({
  publishingApi: {
    listConnections: vi.fn(),
  },
}));

import { OnboardingPlatformStep } from "@/components/onboarding/OnboardingPlatformStep";
import { publishingApi } from "@/lib/api";

function renderStep() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <OnboardingPlatformStep clientId="client-1" onContinue={vi.fn()} onSkip={vi.fn()} />
    </QueryClientProvider>,
  );
}

const linkedin = { platform: "linkedin" as const, connected: true, account_identifier: "Alice", linkedin_org_capable: false };

describe("OnboardingPlatformStep LinkedIn Company Page gate (s32)", () => {
  afterEach(() => {
    delete process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED;
  });

  it("passes the backend flag: build flag on, backend flag off means no Company Page offer", async () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [linkedin], linkedin_org_posting_enabled: false });
    renderStep();
    expect(await screen.findByText("Posting to a Company Page is not available yet.")).toBeInTheDocument();
    expect(screen.queryByText(/New: publish to a Company Page/)).toBeNull();
  });

  it("offers it when both flags are on", async () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [linkedin], linkedin_org_posting_enabled: true });
    renderStep();
    expect(await screen.findByText(/New: publish to a Company Page/)).toBeInTheDocument();
    expect(screen.queryByText("Posting to a Company Page is not available yet.")).toBeNull();
  });
});
