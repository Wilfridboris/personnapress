import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ClientDetail } from "@/components/clients/ClientDetail";
import type { ClientResponse } from "@/lib/types";

// Mock next/navigation
const mockRefresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: mockRefresh }),
}));

// Mock next/link — renders a plain anchor
vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: unknown; className?: string }) => (
    <a href={href} className={className}>{children as never}</a>
  ),
}));

// Mock APIs
vi.mock("@/lib/api", () => ({
  jobsApi: {},
  clientsApi: {
    get: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    ingest: vi.fn(),
    deleteSample: vi.fn(),
  },
}));

// Mock useClientStore — ClientDetail accesses via .getState() only
const mockStoreState = {
  clients: [] as { id: string }[],
  addClient: vi.fn(),
  updateClient: vi.fn(),
  updateClientName: vi.fn(),
  removeClient: vi.fn(),
  setActiveClientId: vi.fn(),
};

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: Object.assign(vi.fn(), {
    getState: vi.fn(() => mockStoreState),
  }),
}));

// Mock useJobStatus — configurable per test; defaults to no active job
const mockUseJobStatus = vi.hoisted(() => vi.fn().mockReturnValue({ job: null }));

vi.mock("@/hooks/useJobStatus", () => ({
  useJobStatus: (...args: unknown[]) => mockUseJobStatus(...args),
  isJobTerminal: () => false,
}));

// Mock TanStack Query
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
}));

// Mock child components not under test
const mockTriggerFileInput = vi.hoisted(() => vi.fn());
vi.mock("@/components/clients/FileUploadPanel", async () => {
  const React = await import("react");
  return {
    FileUploadPanel: React.forwardRef(function FileUploadPanel(_props: unknown, ref: React.Ref<unknown>) {
      React.useImperativeHandle(ref, () => ({ triggerFileInput: mockTriggerFileInput }));
      return null;
    }),
  };
});
vi.mock("@/components/clients/LowConfidenceBanner", () => ({
  LowConfidenceBanner: () => null,
}));
vi.mock("@/components/clients/ClientDetailTabs", () => ({
  // Render profileVoiceContent so that the brand voice section is visible
  ClientDetailTabs: ({ profileVoiceContent }: { profileVoiceContent: unknown }) => (
    <div>{profileVoiceContent as never}</div>
  ),
}));
vi.mock("@/components/publishing/PlatformConnectionsClient", () => ({
  PlatformConnectionsClient: () => null,
}));

import { clientsApi } from "@/lib/api";

function makeClient(overrides: Partial<ClientResponse> = {}): ClientResponse {
  return {
    id: "client-abc",
    name: "Acme Inc",
    website_url: "https://acme.com",
    brand_voice_profile: { summary: "test voice", low_confidence: false } as never,
    job_id: null,
    campaign_count: 2,
    voice_samples: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("ClientDetail – Refresh voice profile button", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  it("shows the refresh button when a voice profile exists and no active job", () => {
    render(<ClientDetail client={makeClient()} />);
    expect(screen.getByRole("button", { name: /refresh voice profile/i })).toBeInTheDocument();
  });

  it("does not show the refresh button when client.job_id is set (ingestion active)", () => {
    render(<ClientDetail client={makeClient({ job_id: "job-123" })} />);
    expect(screen.queryByRole("button", { name: /refresh voice profile/i })).not.toBeInTheDocument();
  });

  it("does not show the refresh button when no voice profile exists", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: null })} />);
    expect(screen.queryByRole("button", { name: /refresh voice profile/i })).not.toBeInTheDocument();
  });

  it("opens the confirmation modal when the refresh button is clicked", () => {
    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /refresh voice profile/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("Re-analyze voice profile?")).toBeInTheDocument();
  });

  it("calls clientsApi.ingest and closes the modal on confirm", async () => {
    vi.mocked(clientsApi.ingest).mockResolvedValue({ job_id: "new-job-789" });

    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /refresh voice profile/i }));
    fireEvent.click(screen.getByRole("button", { name: /^re-analyze$/i }));

    await waitFor(() => {
      expect(clientsApi.ingest).toHaveBeenCalledWith("client-abc");
    });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("does not show the refresh button when the polled job has failed (AC#5)", () => {
    mockUseJobStatus.mockReturnValue({ job: { status: "failed" } });
    render(<ClientDetail client={makeClient({ job_id: "job-123" })} />);
    expect(screen.queryByRole("button", { name: /refresh voice profile/i })).not.toBeInTheDocument();
  });

  it("shows an error alert and keeps the modal open when clientsApi.ingest rejects", async () => {
    vi.mocked(clientsApi.ingest).mockRejectedValue(new Error("Network failure"));

    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /refresh voice profile/i }));
    fireEvent.click(screen.getByRole("button", { name: /^re-analyze$/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Network failure");
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("ClientDetail – Writing samples (Story 26.3)", () => {
  const samples = [
    { text: "First sample from the website.", source: "scrape" as const, added_at: "2026-09-01T00:00:00Z" },
    { text: "Second sample from the questionnaire.", source: "questionnaire" as const, added_at: "2026-09-01T00:00:00Z" },
    { text: "Third sample from a voice note.", source: "transcript" as const, added_at: "2026-09-01T00:00:00Z" },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  it("shows the quiet empty state when no samples are stored", () => {
    render(<ClientDetail client={makeClient({ voice_samples: null })} />);
    expect(
      screen.getByText("No writing samples stored yet. Rescan your website or add questionnaire samples to collect some."),
    ).toBeInTheDocument();
  });

  it("renders each sample with its plain-language source label", () => {
    render(<ClientDetail client={makeClient({ voice_samples: samples })} />);
    expect(screen.getByText("Website")).toBeInTheDocument();
    expect(screen.getByText("Questionnaire")).toBeInTheDocument();
    expect(screen.getByText("Voice note")).toBeInTheDocument();
    expect(screen.getByText("Second sample from the questionnaire.")).toBeInTheDocument();
  });

  it("deletes after inline confirmation, sending the index and the sample text", async () => {
    vi.mocked(clientsApi.deleteSample).mockResolvedValue(undefined);
    render(<ClientDetail client={makeClient({ voice_samples: samples })} />);

    fireEvent.click(screen.getAllByRole("button", { name: "Delete this writing sample" })[1]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));

    await waitFor(() => {
      expect(clientsApi.deleteSample).toHaveBeenCalledWith("client-abc", 1, "Second sample from the questionnaire.");
    });
    await waitFor(() => {
      expect(screen.queryByText("Second sample from the questionnaire.")).not.toBeInTheDocument();
    });
  });

  it("restores the row, explains, and refreshes when the delete is refused", async () => {
    vi.mocked(clientsApi.deleteSample).mockRejectedValue(new Error("SAMPLE_CHANGED"));
    render(<ClientDetail client={makeClient({ voice_samples: samples })} />);

    fireEvent.click(screen.getAllByRole("button", { name: "Delete this writing sample" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("could not be deleted");
    expect(screen.getByText("First sample from the website.")).toBeInTheDocument();
    expect(mockRefresh).toHaveBeenCalled();
  });

  it("re-seeds the list when the server sends new samples (after a rescan)", () => {
    const { rerender } = render(<ClientDetail client={makeClient({ voice_samples: samples })} />);
    const rescanned = [{ text: "Fresh sample after rescan.", source: "scrape" as const, added_at: "2026-10-01T00:00:00Z" }];
    rerender(<ClientDetail client={makeClient({ voice_samples: rescanned })} />);
    expect(screen.getByText("Fresh sample after rescan.")).toBeInTheDocument();
    expect(screen.queryByText("First sample from the website.")).not.toBeInTheDocument();
  });
});

describe("ClientDetail – no voice profile yet", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  it("Upload content is a button that opens the Content files picker", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: null })} />);
    expect(screen.queryByRole("link", { name: "Upload content" })).not.toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Upload content" });
    expect(button).toHaveAttribute("type", "button");
    fireEvent.click(button);
    expect(mockTriggerFileInput).toHaveBeenCalledTimes(1);
  });

  it("Complete questionnaire links to the questionnaire mode", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: null })} />);
    expect(screen.getByRole("link", { name: "Complete questionnaire" })).toHaveAttribute(
      "href",
      "/clients/client-abc/voice?mode=questionnaire",
    );
  });

  it("gives the failed-refresh questionnaire link a 44 px target", () => {
    mockUseJobStatus.mockReturnValue({ job: { status: "failed" } });
    render(<ClientDetail client={makeClient({ job_id: "job-1" })} />);
    expect(screen.getByText(/refresh could not be completed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Complete questionnaire" })).toHaveClass("min-h-11", "inline-flex", "items-center");
  });
});
