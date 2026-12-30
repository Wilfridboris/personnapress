import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { ClientDetail } from "@/components/clients/ClientDetail";
import type { ClientResponse } from "@/lib/types";

// Mock next/navigation
const mockRefresh = vi.hoisted(() => vi.fn());
const mockPush = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, refresh: mockRefresh }),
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
    voicePreview: vi.fn(),
  },
  publishingApi: {
    listConnections: vi.fn(),
  },
}));

// Mock useClientStore — ClientDetail accesses via .getState() only
const mockStoreState = {
  clients: [] as { id: string; name?: string }[],
  activeClientId: null as string | null,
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
  // Render every panel so all are visible.
  ClientDetailTabs: ({
    profileContent,
    voiceContent,
    connectionsContent,
  }: {
    profileContent: unknown;
    voiceContent: unknown;
    connectionsContent: unknown;
  }) => (
    <div>
      {profileContent as never}
      {voiceContent as never}
      {connectionsContent as never}
    </div>
  ),
}));
const mockConnectionsProps = vi.hoisted(() => vi.fn());
vi.mock("@/components/publishing/PlatformConnectionsClient", () => ({
  PlatformConnectionsClient: (props: unknown) => {
    mockConnectionsProps(props);
    return null;
  },
}));

import { clientsApi, publishingApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";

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

  it("moves focus to No when the delete is asked, and back to the delete button on No or Esc (s43)", () => {
    render(<ClientDetail client={makeClient({ voice_samples: samples })} />);
    fireEvent.click(screen.getAllByRole("button", { name: "Delete this writing sample" })[0]);
    const group = screen.getByRole("group", { name: "Delete this writing sample?" });
    expect(screen.getByRole("button", { name: "No" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    expect(screen.getAllByRole("button", { name: "Delete this writing sample" })[0]).toHaveFocus();
    expect(group).not.toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Delete this writing sample" })[0]);
    fireEvent.keyDown(screen.getByRole("button", { name: "No" }), { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Delete this writing sample?" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Delete this writing sample" })[0]).toHaveFocus();
  });

  it("after a delete moves focus to the next row's delete, else the previous one, else the heading (s43)", async () => {
    vi.mocked(clientsApi.deleteSample).mockResolvedValue(undefined);
    const deletes = () => screen.getAllByRole("button", { name: "Delete this writing sample" });
    const view = render(<ClientDetail client={makeClient({ voice_samples: samples })} />);
    // Middle row: the next row (now in its place) takes focus.
    fireEvent.click(deletes()[1]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(deletes()).toHaveLength(2));
    await waitFor(() => expect(deletes()[1]).toHaveFocus());
    expect(deletes()[1].closest("div.p-4")).toHaveTextContent("Third sample from a voice note.");
    // Last row: the previous row takes focus.
    fireEvent.click(deletes()[1]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(deletes()).toHaveLength(1));
    await waitFor(() => expect(deletes()[0]).toHaveFocus());
    // The only row: the heading takes focus.
    fireEvent.click(deletes()[0]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    const heading = screen.getByRole("heading", { level: 2, name: "Writing samples" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(heading).toHaveAttribute("tabindex", "-1");
    view.unmount();
  });

  it("returns focus to the row's delete button when the delete is refused (s43)", async () => {
    vi.mocked(clientsApi.deleteSample).mockRejectedValue(new Error("SAMPLE_CHANGED"));
    render(<ClientDetail client={makeClient({ voice_samples: samples })} />);
    fireEvent.click(screen.getAllByRole("button", { name: "Delete this writing sample" })[1]);
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await screen.findByRole("alert");
    const restored = screen.getAllByRole("button", { name: "Delete this writing sample" });
    expect(restored).toHaveLength(3);
    await waitFor(() => expect(restored[1]).toHaveFocus());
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

describe("ClientDetail – brand voice preview (s31)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStoreState.clients = [];
    mockUseJobStatus.mockReturnValue({ job: null });
  });

  const profile = {
    voice_anchor_sentences: ["", "We ship small, then we listen."],
    signature_phrases: ["Plain words win."],
  } as never;

  it("shows the stored anchor sentence with Edit, in place of the old generated line", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: profile })} />);
    expect(screen.getByRole("heading", { name: "Brand voice" })).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("An example in Acme Inc's voice")).toBeInTheDocument();
    expect(screen.getByText("We ship small, then we listen.").tagName).toBe("BLOCKQUOTE");
    expect(screen.getByRole("link", { name: "Edit" })).toHaveAttribute("href", "/clients/client-abc/voice");
    expect(screen.queryByText("Voice profile has been generated.")).not.toBeInTheDocument();
    expect(clientsApi.voicePreview).not.toHaveBeenCalled();
  });

  it("falls back to a signature phrase when no anchor sentence is stored", () => {
    render(
      <ClientDetail client={makeClient({ brand_voice_profile: { signature_phrases: ["Plain words win."] } as never })} />,
    );
    expect(screen.getByText("Plain words win.").tagName).toBe("BLOCKQUOTE");
  });

  it("Show another example asks the AI preview and shows its sentence", async () => {
    vi.mocked(clientsApi.voicePreview).mockResolvedValue({ preview: "Here is a fresh line in our voice." });
    render(<ClientDetail client={makeClient({ brand_voice_profile: profile })} />);
    fireEvent.click(screen.getByRole("button", { name: "Show another example" }));
    expect(await screen.findByText("Here is a fresh line in our voice.")).toBeInTheDocument();
    expect(clientsApi.voicePreview).toHaveBeenCalledWith("client-abc");
    expect(screen.queryByText("We ship small, then we listen.")).not.toBeInTheDocument();
  });

  it("keeps the stored sentence and shows a plain error when the example fails", async () => {
    vi.mocked(clientsApi.voicePreview).mockRejectedValue(new Error("RATE_LIMITED"));
    render(<ClientDetail client={makeClient({ brand_voice_profile: profile })} />);
    fireEvent.click(screen.getByRole("button", { name: "Show another example" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "PersonPress could not write another example. Try again in a moment.",
    );
    expect(screen.getByText("We ship small, then we listen.")).toBeInTheDocument();
  });

  it("keeps the setup prompts when the brand voice is not ready", () => {
    render(<ClientDetail client={makeClient({ brand_voice_profile: null })} />);
    expect(screen.getByText("Not set up yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show another example" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Complete questionnaire" })).toBeInTheDocument();
  });
});

describe("ClientDetail – delete client (s31)", () => {
  const samples = Array.from({ length: 4 }, (_, i) => ({
    text: `Sample ${i}`,
    source: "scrape" as const,
    added_at: "2026-09-01T00:00:00Z",
  }));

  beforeEach(() => {
    vi.clearAllMocks();
    mockUseJobStatus.mockReturnValue({ job: null });
    useUIStore.setState({ toasts: [] });
    mockStoreState.clients = [
      { id: "client-abc", name: "Acme Inc" },
      { id: "client-beta", name: "Beta Co" },
    ];
    mockStoreState.activeClientId = "client-abc";
    mockStoreState.removeClient.mockImplementation((id: string) => {
      mockStoreState.clients = mockStoreState.clients.filter((c) => c.id !== id);
      if (mockStoreState.activeClientId === id) mockStoreState.activeClientId = mockStoreState.clients[0]?.id ?? null;
    });
    vi.mocked(publishingApi.listConnections).mockResolvedValue({
      items: [
        { platform: "x", connected: true },
        { platform: "linkedin", connected: true },
        { platform: "threads", connected: true },
        { platform: "wordpress", connected: false },
      ],
      linkedin_org_posting_enabled: false,
    });
  });

  async function openDialog(overrides: Partial<ClientResponse> = {}) {
    render(<ClientDetail client={makeClient({ campaign_count: 12, voice_samples: samples, ...overrides })} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getByText("3 connections and their tokens")).toBeInTheDocument());
    return dialog;
  }

  it("lists what goes with real counts, irreversible, danger with Cancel focused", async () => {
    const dialog = await openDialog();
    expect(within(dialog).getByRole("heading", { name: "Delete Acme Inc?" })).toBeInTheDocument();
    expect(within(dialog).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "12 Campaigns and their posts",
      "The brand voice and its 4 samples",
      "3 connections and their tokens",
      "Uploaded files and images",
    ]);
    expect(within(dialog).getByText("This cannot be undone.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(publishingApi.listConnections).toHaveBeenCalledWith("client-abc");
  });

  it.each([
    [false, true],
    [true, false],
  ])("warns about the YouTube of another Client (same channel there: %s)", async (channel_shared, warns) => {
    vi.mocked(publishingApi.listConnections).mockResolvedValue({
      items: [
        { platform: "x", connected: true },
        { platform: "linkedin", connected: true },
        { platform: "youtube", connected: true, youtube_on_other_client: true, channel_shared },
      ],
      linkedin_org_posting_enabled: false,
    });
    const dialog = await openDialog();
    expect(within(dialog).queryAllByText(/its YouTube connection may need reconnecting/)).toHaveLength(warns ? 1 : 0);
  });

  it("keeps Delete disabled until the Client name is typed", async () => {
    const dialog = await openDialog();
    const confirm = within(dialog).getByRole("button", { name: "Delete Acme Inc" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme" } });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    expect(confirm).toBeEnabled();
  });

  it("deletes, names the Client now active in a toast, and opens All clients", async () => {
    vi.mocked(clientsApi.delete).mockResolvedValue(undefined);
    const dialog = await openDialog();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete Acme Inc" }));

    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/clients"));
    expect(clientsApi.delete).toHaveBeenCalledWith("client-abc");
    expect(mockStoreState.removeClient).toHaveBeenCalledWith("client-abc");
    expect(useUIStore.getState().toasts.map((t) => t.message)).toEqual([
      "Deleted Acme Inc. Beta Co is now your active Client.",
    ]);
  });

  it("asks for a new Client when none is left", async () => {
    mockStoreState.clients = [{ id: "client-abc", name: "Acme Inc" }];
    vi.mocked(clientsApi.delete).mockResolvedValue(undefined);
    const dialog = await openDialog();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete Acme Inc" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/clients"));
    expect(useUIStore.getState().toasts.map((t) => t.message)).toEqual([
      "Deleted Acme Inc. Add a Client to keep going.",
    ]);
  });

  it("shows a failed delete inside the open dialog and stays", async () => {
    vi.mocked(clientsApi.delete).mockRejectedValue(new Error("This client could not be deleted right now."));
    const dialog = await openDialog();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete Acme Inc" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This client could not be deleted right now.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
    expect(mockStoreState.removeClient).not.toHaveBeenCalled();
  });

  it("still lets the user delete when the connections cannot be counted", async () => {
    vi.mocked(publishingApi.listConnections).mockRejectedValue(new Error("offline"));
    render(<ClientDetail client={makeClient({ campaign_count: 1, voice_samples: null, brand_voice_profile: null })} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getByText("Its connections and their tokens")).toBeInTheDocument());
    expect(within(dialog).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "1 Campaign and its posts",
      "Its connections and their tokens",
      "Uploaded files and images",
    ]);
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    expect(within(dialog).getByRole("button", { name: "Delete Acme Inc" })).toBeEnabled();
  });
});

describe("ClientDetail – s31 review fixes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseJobStatus.mockReturnValue({ job: null });
    mockStoreState.clients = [{ id: "client-abc", name: "Acme Inc" }];
    mockStoreState.activeClientId = "client-abc";
  });

  it("embeds the connections in the tab, so the page keeps one H1", () => {
    render(<ClientDetail client={makeClient()} />);
    expect(mockConnectionsProps).toHaveBeenCalledWith(expect.objectContaining({ clientId: "client-abc", embedded: true }));
  });

  it("never blocks Delete on the count: pending reads without a number and confirms once the name is typed", async () => {
    vi.mocked(publishingApi.listConnections).mockReturnValue(new Promise(() => {}));
    render(<ClientDetail client={makeClient({ campaign_count: 0, voice_samples: null, brand_voice_profile: null })} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Its connections and their tokens")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/to confirm/), { target: { value: "Acme Inc" } });
    expect(within(dialog).getByRole("button", { name: "Delete Acme Inc" })).toBeEnabled();
  });

  it("ignores an earlier open's count after reopening, and a count that lands after close", async () => {
    let first!: (v: unknown) => void;
    let second!: (v: unknown) => void;
    const reply = (n: number) => ({
      items: Array.from({ length: n }, (_, i) => ({ platform: `p${i}`, connected: true })),
      linkedin_org_posting_enabled: false,
    });
    vi.mocked(publishingApi.listConnections)
      .mockReturnValueOnce(new Promise((r) => { first = r; }) as never)
      .mockReturnValueOnce(new Promise((r) => { second = r; }) as never);

    render(<ClientDetail client={makeClient({ campaign_count: 0, voice_samples: null, brand_voice_profile: null })} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Delete client" }));

    second(reply(2));
    expect(await screen.findByText("2 connections and their tokens")).toBeInTheDocument();
    first(reply(5));
    await Promise.resolve();
    await Promise.resolve();
    expect(screen.queryByText("5 connections and their tokens")).not.toBeInTheDocument();
    expect(screen.getByText("2 connections and their tokens")).toBeInTheDocument();
  });

  it("shows the rebuilt brand voice when the rebuild completes, dropping the old AI example", async () => {
    const oldProfile = { voice_anchor_sentences: ["The old line."] } as never;
    const newProfile = { voice_anchor_sentences: ["The rebuilt line."] } as never;
    vi.mocked(clientsApi.voicePreview).mockResolvedValue({ preview: "An AI example." });
    vi.mocked(clientsApi.ingest).mockResolvedValue({ job_id: "job-new" });
    vi.mocked(clientsApi.get).mockResolvedValue(makeClient({ brand_voice_profile: newProfile }));

    render(<ClientDetail client={makeClient({ brand_voice_profile: oldProfile })} />);
    fireEvent.click(screen.getByRole("button", { name: "Show another example" }));
    expect(await screen.findByText("An AI example.")).toBeInTheDocument();

    mockUseJobStatus.mockImplementation((id: unknown) =>
      id === "job-new" ? { job: { status: "completed" } } : { job: null },
    );
    fireEvent.click(screen.getByRole("button", { name: /^update brand voice$/i }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));

    expect(await screen.findByText("The rebuilt line.")).toBeInTheDocument();
    expect(clientsApi.get).toHaveBeenCalledWith("client-abc");
    expect(screen.queryByText("An AI example.")).not.toBeInTheDocument();
    expect(screen.queryByText("The old line.")).not.toBeInTheDocument();
  });
});
