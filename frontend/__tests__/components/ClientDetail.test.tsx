import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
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

describe("ClientDetail – Update brand voice button", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  it("shows the refresh button when a voice profile exists and no active job", () => {
    render(<ClientDetail client={makeClient()} />);
    expect(screen.getByRole("button", { name: /^update brand voice$/i })).toBeInTheDocument();
  });

  it("does not show the refresh button when client.job_id is set (ingestion active)", () => {
    render(<ClientDetail client={makeClient({ job_id: "job-123" })} />);
    expect(screen.queryByRole("button", { name: /^update brand voice$/i })).not.toBeInTheDocument();
  });

  it("announces scraping as a status with a spinner, and does not pulse", () => {
    render(<ClientDetail client={makeClient({ job_id: "job-123" })} />);
    const status = screen.getByText(/Scraping/).closest('[role="status"]')!;
    expect(status).toBeTruthy();
    const spinner = status.querySelector("svg")!;
    expect(spinner).toHaveAttribute("aria-hidden", "true");
    expect(spinner.getAttribute("class")).toContain("motion-safe:animate-spin");
    expect(status.className).not.toContain("pulse");
  });

  it("does not show the refresh button when no voice profile exists", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: null })} />);
    expect(screen.queryByRole("button", { name: /^update brand voice$/i })).not.toBeInTheDocument();
  });

  it("opens the confirmation modal when the refresh button is clicked", () => {
    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Update brand voice?" })).toBeInTheDocument();
    expect(
      screen.getByText("The current brand voice stays until the new one is ready.")
    ).toBeInTheDocument();
    expect(screen.getByText("Uploaded files are kept.")).toBeInTheDocument();
    // Default tone: the confirm button takes focus.
    expect(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" })
    ).toHaveFocus();
  });

  it("calls clientsApi.ingest and closes the modal on confirm", async () => {
    vi.mocked(clientsApi.ingest).mockResolvedValue({ job_id: "new-job-789" });

    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));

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
    expect(screen.queryByRole("button", { name: /^update brand voice$/i })).not.toBeInTheDocument();
  });

  it("shows an error alert and keeps the modal open when clientsApi.ingest rejects", async () => {
    vi.mocked(clientsApi.ingest).mockRejectedValue(new Error("Network failure"));

    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Network failure");
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it.each([
    ["a non-Error value", "boom"],
    ["an Error without a message", new Error("")],
  ])("shows the shared fallback when ingest rejects with %s", async (_label, reason) => {
    vi.mocked(clientsApi.ingest).mockRejectedValue(reason);
    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Could not start the brand voice update. Try again."
      )
    );
  });

  it("keeps the current brand voice when the update fails, as the dialog says", async () => {
    vi.mocked(clientsApi.ingest).mockResolvedValue({ job_id: "new-job-789" });
    mockUseJobStatus.mockImplementation((id: unknown) =>
      id === "new-job-789" ? { job: { status: "failed" } } : { job: null }
    );
    render(<ClientDetail client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));

    expect(await screen.findByText(/Your previous profile has been kept/)).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't extract content/)).not.toBeInTheDocument();
  });
});

describe("ClientDetail – website change dialog (Kit 4.4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  it("states that the brand voice is removed now, as a danger dialog with Cancel focused", () => {
    render(<ClientDetail client={makeClient()} />);
    fireEvent.change(screen.getByLabelText("Website URL"), {
      target: { value: "https://new-acme.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    const dialog = screen.getByRole("dialog");
    expect(
      within(dialog).getByRole("heading", { name: "Change the website and rebuild the brand voice?" })
    ).toBeInTheDocument();
    const items = within(dialog).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([
      "The current brand voice is removed now.",
      "A new brand voice is built from new-acme.com.",
    ]);
    const described = document.getElementById(dialog.getAttribute("aria-describedby")!)!;
    expect(described.lastElementChild).toHaveTextContent("This cannot be undone.");
    const confirm = within(dialog).getByRole("button", { name: "Save and update brand voice" });
    expect(confirm).toHaveClass("bg-danger");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
  });

  it("shows a failed website change inside the open dialog", async () => {
    vi.mocked(clientsApi.patch).mockRejectedValue(new Error("That website could not be reached."));
    render(<ClientDetail client={makeClient()} />);
    fireEvent.change(screen.getByLabelText("Website URL"), {
      target: { value: "https://new-acme.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save and update brand voice" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("That website could not be reached.");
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
      screen.getByText("No writing samples stored yet. Update brand voice from your website or add questionnaire samples to collect some."),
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
