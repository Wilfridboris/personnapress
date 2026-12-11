/** Batch 10 (s30): the sign-in return to "Post my media" step 2 carries its Client. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { useState, type ReactNode } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let params = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => params,
  usePathname: () => "/campaigns/new/media",
}));

const api = vi.hoisted(() => ({
  uploadImage: vi.fn(),
  startVideoUpload: vi.fn(),
  confirmVideo: vi.fn(),
  remove: vi.fn(),
  plan: vi.fn(),
  create: vi.fn(),
}));
vi.mock("@/lib/mediaStagingApi", () => ({ mediaStagingApi: api, CANCELLED_CODE: "UPLOAD_CANCELLED" }));

import PostMyMediaPage from "@/app/(app)/campaigns/new/media/page";
import { useClientStore } from "@/lib/stores/useClientStore";
import { writeStagedItems } from "@/lib/mediaStagingSession";
import type { ClientListItem } from "@/lib/types";

const LATER = new Date(Date.now() + 23 * 3600_000).toISOString();

function Wrapper({ children }: { children: ReactNode }) {
  const [qc] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function stage(clientId: string, token: string) {
  writeStagedItems(clientId, [
    { key: token, kind: "image", name: `${token}.jpg`, status: "ready", token, uploadToken: null, stagedId: `s-${token}`, previewUrl: "https://cdn/x.jpg", expiresAt: LATER, durationSeconds: null, width: null, height: null },
  ]);
}

beforeEach(() => {
  sessionStorage.clear();
  Object.values(api).forEach((fn) => fn.mockReset());
  api.plan.mockResolvedValue({ platforms: [], unconnected: [] });
  api.remove.mockResolvedValue(undefined);
  useClientStore.setState({
    clients: [
      { id: "c1", name: "Acme" },
      { id: "c2", name: "Bakery" },
    ] as ClientListItem[],
    activeClientId: "c1",
    isInitialized: true,
    loadFailed: false,
  });
});

describe("Post my media sign-in return", () => {
  it("switches to the Client the sign-in was for and opens its step 2", async () => {
    stage("c2", "tok-c2");
    params = new URLSearchParams("step=2&client=c2&connected=threads");
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    await waitFor(() => expect(useClientStore.getState().activeClientId).toBe("c2"));
    expect(await screen.findByText("For Bakery")).toBeInTheDocument();
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Choose where it goes");
    await waitFor(() => expect(api.plan).toHaveBeenCalledWith("c2", ["tok-c2"]));
    expect(api.plan).not.toHaveBeenCalledWith("c1", expect.anything());
    expect(screen.getByText("Threads is connected.")).toBeInTheDocument();
  });

  it("ignores step 2 for a Client the user does not have", () => {
    stage("c1", "tok-c1");
    params = new URLSearchParams("step=2&client=c9");
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(useClientStore.getState().activeClientId).toBe("c1");
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Add media");
    expect(api.plan).not.toHaveBeenCalled();
  });

  it("opens step 2 when the return is for the active Client", async () => {
    stage("c1", "tok-c1");
    params = new URLSearchParams("step=2&client=c1");
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Choose where it goes");
    await waitFor(() => expect(api.plan).toHaveBeenCalledWith("c1", ["tok-c1"]));
  });
});
