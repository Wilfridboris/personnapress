/**
 * Batch 15 (s43): WCAG 2.2 AA axe check of the Client page and its tabs
 * (Profile, Brand voice, Connections), the Brand voice page with the profile
 * review and the questionnaire, and the Connections page with the Meta page
 * picker open. Real components; only the API is a fake.
 */
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { ClientResponse, PlatformConnectionStatus } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

const search = vi.hoisted(() => ({ params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => search.params,
  usePathname: () => "/clients/client-1",
}));

const CONNECTIONS: PlatformConnectionStatus[] = [
  { platform: "linkedin", connected: true, account_identifier: "Jane Doe", linkedin_target: "personal", health: "connected", missing_permissions: [] },
  { platform: "x", connected: true, account_identifier: "@acme", health: "reconnect_needed", reconnect_reason: "expired", missing_permissions: [] },
  { platform: "wordpress", connected: false },
  { platform: "webflow", connected: false },
  { platform: "github_pages", connected: false },
];

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    clientsApi: {
      get: vi.fn(async () => ({ id: "client-1", name: "Acme Bakery" })),
      patch: vi.fn(),
      delete: vi.fn(),
      ingest: vi.fn(),
      deleteSample: vi.fn(),
      voicePreview: vi.fn(async () => ({ preview: "Fresh bread every morning, baked by people who care." })),
    },
    jobsApi: { get: vi.fn() },
    filesApi: {
      list: vi.fn(async () => ({
        files: [{ filename: "menu.pdf", size: 120_000, uploaded_at: "2026-11-30T12:00:00Z" }],
        count: 1,
        limit: 10,
      })),
      delete: vi.fn(),
    },
    deliveryTokensApi: { list: vi.fn(async () => ({ items: [] })), create: vi.fn(), revoke: vi.fn() },
    publishingApi: {
      listConnections: vi.fn(async () => ({ items: CONNECTIONS, linkedin_org_posting_enabled: true })),
      selectMetaPage: vi.fn(),
      listGitHubRepos: vi.fn(async () => ({ repos: [] })),
    },
  };
});

import { ClientDetail } from "@/components/clients/ClientDetail";
import { VoiceSetupPage } from "@/components/clients/VoiceSetupPage";
import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { PageHeader } from "@/components/ui/PageHeader";
import { ToastContainer } from "@/components/ui/Toast";
import { useUIStore } from "@/lib/stores/useUIStore";


function client(overrides: Partial<ClientResponse> = {}): ClientResponse {
  return {
    id: "client-1",
    name: "Acme Bakery",
    website_url: "https://acme.example",
    brand_voice_profile: {
      tone: ["warm", "plain"],
      target_audience: "Neighbours who buy bread daily",
      voice_brief: "Warm, plain and local.",
      signature_phrases: ["baked this morning"],
      voice_anchor_sentences: ["We bake before the sun is up."],
      formality_scale: 3,
      low_confidence: false,
    },
    voice_samples: [
      { source: "scrape", text: "We bake before the sun is up, every day.", added_at: "2026-11-30T12:00:00Z" },
    ] as ClientResponse["voice_samples"],
    job_id: null,
    campaign_count: 4,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      {ui}
      <ToastContainer />
    </QueryClientProvider>,
  );
}

function clientPage(c: ClientResponse = client()) {
  return wrap(
    <main>
      <PageHeader title={c.name} />
      <ClientDetail client={c} />
    </main>,
  );
}

beforeEach(() => {
  search.params = new URLSearchParams();
  useUIStore.setState({ toasts: [] });
  window.history.replaceState(null, "", "/clients/client-1");
});
afterEach(() => {
  document.cookie = "meta_page_options=; max-age=0; path=/";
});

describe("Client page a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("Profile tab", async () => {
    const { container } = clientPage();
    expect(screen.getByRole("tab", { name: "Profile" })).toHaveAttribute("aria-selected", "true");
    await expectNoSeriousViolations(container);
  });

  it("Brand voice tab with a profile, files and samples", async () => {
    search.params = new URLSearchParams({ tab: "voice" });
    const { container } = clientPage();
    await screen.findByText("menu.pdf");
    await expectNoSeriousViolations(container);
  });

  it("Brand voice tab with no profile yet", async () => {
    search.params = new URLSearchParams({ tab: "voice" });
    const { container } = clientPage(client({ brand_voice_profile: null, voice_samples: [] }));
    await screen.findByText("menu.pdf");
    await expectNoSeriousViolations(container);
  });

  it("Connections tab", async () => {
    search.params = new URLSearchParams({ tab: "connections" });
    const { container } = clientPage();
    await screen.findAllByRole("button", { name: /Disconnect/ });
    await expectNoSeriousViolations(container);
  });

  it("delete confirmation dialog", async () => {
    clientPage();
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));
    await screen.findByRole("dialog");
    await expectNoSeriousViolations(document.body);
  });
});

describe("Brand voice page a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("profile review", async () => {
    const { container } = wrap(<main><VoiceSetupPage client={client()} /></main>);
    await waitFor(() => expect(container.querySelector("h1")).not.toBeNull());
    await expectNoSeriousViolations(container);
  });

  it("questionnaire", async () => {
    const { container } = wrap(<main><VoiceSetupPage client={client()} initialMode="questionnaire" /></main>);
    await waitFor(() => expect(container.querySelector("h1")).not.toBeNull());
    await expectNoSeriousViolations(container);
  });
});

describe("Connections page a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("lists the connections", async () => {
    const { container } = wrap(<main><PlatformConnectionsClient clientId="client-1" /></main>);
    await screen.findAllByRole("button", { name: /Disconnect/ });
    await expectNoSeriousViolations(container);
  });

  it("with the Meta page picker open", async () => {
    const options = {
      clientId: "client-1",
      pages: [
        { id: "p1", name: "Acme Bakery", has_instagram: false, instagram_username: null },
        { id: "p2", name: "Acme Cafe", has_instagram: true, instagram_username: "acmecafe" },
      ],
    };
    document.cookie = `meta_page_options=${encodeURIComponent(JSON.stringify(options))}; path=/`;
    window.history.pushState({}, "", "/clients/client-1/connections?meta_picker=1");
    wrap(<main><PlatformConnectionsClient clientId="client-1" /></main>);
    await screen.findByRole("radiogroup", { name: "Facebook Page" });
    await expectNoSeriousViolations(document.body);
  });
});
