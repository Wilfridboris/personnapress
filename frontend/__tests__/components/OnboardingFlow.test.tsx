import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { OnboardingFlow } from "@/components/onboarding/OnboardingFlow";

// Mock next/navigation
const mockPush = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));

// Mock APIs
vi.mock("@/lib/api", async (importOriginal) => ({
  APIError: (await importOriginal<typeof import("@/lib/api")>()).APIError,
  accountApi: {
    getMe: vi.fn(),
  },
  authApi: {
    completeOnboarding: vi.fn(),
    patchOnboardingStep: vi.fn().mockResolvedValue({ status: "ok", onboarding_step: 1 }),
  },
  clientsApi: {
    create: vi.fn(),
    get: vi.fn(),
    patch: vi.fn(),
    list: vi.fn().mockResolvedValue({ clients: [], plan_at_limit: false }),
    voicePreview: vi.fn(),
  },
  campaignsApi: {
    create: vi.fn(),
  },
  publishingApi: {
    listConnections: vi.fn(),
  },
}));

// Mock VoiceBrainDump (AC: 4). The emitted transcript is configurable per test;
// a nested vi.mock would be hoisted and silently replace this one for the whole file.
let _mockTranscript = "spoken transcript text";
vi.mock("@/components/campaigns/VoiceBrainDump", () => ({
  VoiceBrainDump: ({ onTranscript }: { onTranscript: (t: string) => void }) => (
    <button
      type="button"
      data-testid="voice-record-btn"
      onClick={() => onTranscript(_mockTranscript)}
    >
      Record
    </button>
  ),
}));

// Mock useClientStore -- activeClientId is configurable per test
let _activeClientId: string | null = null;
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string | null }) => unknown) =>
    selector({ activeClientId: _activeClientId }),
}));

// Mock useJobStatus -- configurable per test
let _mockJob: { status: string; error_details?: string } | null = null;
vi.mock("@/hooks/useJobStatus", () => ({
  useJobStatus: () => ({ job: _mockJob }),
}));

// Mock TanStack Query -- OnboardingPlatformStep uses useQuery; PlatformConnectionCard uses useQueryClient
// isSuccess: the clients query has settled, so step 1 Finish later may run.
const DEFAULT_QUERY = { data: { items: [], clients: [] }, isLoading: false, isError: false, isSuccess: true };
const _mockUseQuery = vi.fn().mockReturnValue(DEFAULT_QUERY);
vi.mock("@tanstack/react-query", () => ({
  useQuery: (...args: unknown[]) => _mockUseQuery(...args),
  useQueryClient: vi.fn().mockReturnValue({ invalidateQueries: vi.fn() }),
}));

// BrainDumpInput restores the scroll position with window.scrollTo, which jsdom lacks.
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;

// Stub sessionStorage and localStorage for tests
const _sessionStorage: Record<string, string> = {};
const _localStorage: Record<string, string> = {};

beforeEach(() => {
  // Reset configurable mocks
  _mockJob = null;
  Object.defineProperty(window, "sessionStorage", {
    value: {
      getItem: (k: string) => _sessionStorage[k] ?? null,
      setItem: (k: string, v: string) => { _sessionStorage[k] = v; },
      removeItem: (k: string) => { delete _sessionStorage[k]; },
    },
    writable: true,
  });
  Object.defineProperty(window, "localStorage", {
    value: {
      getItem: (k: string) => _localStorage[k] ?? null,
      setItem: (k: string, v: string) => { _localStorage[k] = v; },
      removeItem: (k: string) => { delete _localStorage[k]; },
    },
    writable: true,
  });
});

import { APIError, accountApi, authApi, clientsApi, campaignsApi } from "@/lib/api";

const BRAIN_DUMP_25 = "A".repeat(25);

// ── Navigation helpers ─────────────────────────────────────────────────────────

async function advanceToStep2() {
  vi.mocked(clientsApi.create).mockResolvedValue({
    id: "client-1",
    name: "Test",
    job_id: null,
  } as never);

  fireEvent.change(screen.getByLabelText(/client name/i), {
    target: { value: "Test" },
  });
  fireEvent.click(screen.getByRole("button", { name: /create client/i }));

  await waitFor(() =>
    expect(screen.getByRole("heading", { level: 1, name: "Your brand voice" })).toBeInTheDocument()
  );
}

async function advanceToStep3() {
  await advanceToStep2();
  // Skip step 2
  fireEvent.click(screen.getByRole("button", { name: "Skip this step" }));
  // Wait for step 3 (brain dump -- new position)
  await waitFor(() => expect(screen.getByLabelText(/your notes/i)).toBeInTheDocument());
}

async function advanceToStep4() {
  vi.mocked(campaignsApi.create).mockResolvedValue({
    campaign_id: "c1",
    job_id: "j1",
  } as never);

  await advanceToStep3();

  fireEvent.change(screen.getByLabelText(/your notes/i), {
    target: { value: BRAIN_DUMP_25 },
  });

  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Write my first Campaign" }));
  });

  // Wait for step 4 (platform connection)
  await waitFor(() => expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument());
}

// ── Step reorder tests (AC: 6) ─────────────────────────────────────────────────

describe("OnboardingFlow -- Step reorder (AC: 6)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("Step 3 renders the notes textarea", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    expect(screen.getByLabelText(/your notes/i)).toBeInTheDocument();
  });

  it("Step 3 shows ProgressIndicator at step 3", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    expect(screen.getByText("3 of 4")).toBeInTheDocument();
    expect(screen.getByText("Notes").closest("li")).toHaveAttribute("aria-current", "step");
  });

  it("Step 4 shows platform connection after the notes submit", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();

    expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument();
  });

  it("completeOnboarding is NOT called at the Step 3 notes submit", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();

    // completeOnboarding must NOT have been called during brain dump step
    expect(authApi.completeOnboarding).not.toHaveBeenCalled();
  });

  it("completeOnboarding IS called when Step 4 Finish later is clicked", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep4();

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));

    await waitFor(() => {
      expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
    });
  });

  it("after Finish later on step 4, navigates to campaign page when campaign exists", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep4();

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith("/campaigns/c1?job_id=j1");
    });
  });

  it("Finish later on Step 3 (notes) calls completeOnboarding and navigates to /dashboard with nudge", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));

    await waitFor(() => {
      expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
      expect(mockPush).toHaveBeenCalledWith("/dashboard?nudge=true");
    });
  });
});

// ── Brain dump submit (AC: 6, formerly Step 4 tests) ─────────────────────────

describe("OnboardingFlow -- Step 3 notes submit", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("calls campaignsApi.create then advances to Step 4", async () => {
    vi.mocked(campaignsApi.create).mockResolvedValue({
      campaign_id: "c1",
      job_id: "j1",
    } as never);

    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.change(screen.getByLabelText(/your notes/i), {
      target: { value: BRAIN_DUMP_25 },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write my first Campaign" }));
    });

    await waitFor(() => {
      expect(campaignsApi.create).toHaveBeenCalledWith({
        client_id: "client-1",
        brain_dump: BRAIN_DUMP_25,
      });
    });
    await waitFor(() => expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument());
  });

  it("shows inline error and stays on Step 3 when campaignsApi.create fails", async () => {
    vi.mocked(campaignsApi.create).mockRejectedValue(
      new Error("Campaign limit reached for this billing cycle.")
    );

    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.change(screen.getByLabelText(/your notes/i), {
      target: { value: BRAIN_DUMP_25 },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write my first Campaign" }));
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /The Campaign was not started.*Campaign limit reached/i
      );
    });
    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/your notes/i)).toBeInTheDocument();
  });

  it("keeps the submit reachable but unavailable below 20 characters, with its reason", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.change(screen.getByLabelText(/your notes/i), { target: { value: "A".repeat(12) } });
    const submit = screen.getByRole("button", { name: "Write my first Campaign" });
    expect(submit).toHaveAttribute("aria-disabled", "true");
    expect(submit).toHaveAccessibleDescription("At least 20 characters.");

    fireEvent.click(submit);
    expect(campaignsApi.create).not.toHaveBeenCalled();
  });

  it("shows the hint and the counter on the notes field", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.change(screen.getByLabelText(/your notes/i), { target: { value: "A".repeat(12) } });
    const notes = screen.getByLabelText(/your notes/i);
    expect(notes).toHaveAccessibleDescription(/At least 20 characters\..*12 \/ 10,000/);
  });

  it("Ctrl+Enter below the minimum does not submit", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    const notes = screen.getByLabelText(/your notes/i);
    fireEvent.change(notes, { target: { value: "A".repeat(12) } });
    fireEvent.keyDown(notes, { key: "Enter", ctrlKey: true });
    expect(campaignsApi.create).not.toHaveBeenCalled();
  });
});

// ── Voice recording in brain dump step (AC: 4) ────────────────────────────────

describe("OnboardingFlow -- Voice recording in the notes (AC: 4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("renders VoiceBrainDump component on Step 3", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    expect(screen.getByTestId("voice-record-btn")).toBeInTheDocument();
  });

  it("voice transcript is appended into the textarea", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    // Set initial text
    fireEvent.change(screen.getByLabelText(/your notes/i), {
      target: { value: "Initial text" },
    });

    // Simulate voice transcript
    fireEvent.click(screen.getByTestId("voice-record-btn"));

    await waitFor(() => {
      const textarea = screen.getByLabelText(/your notes/i) as HTMLTextAreaElement;
      expect(textarea.value).toContain("spoken transcript text");
    });
  });

  it("empty transcript is not appended (20-7 guard)", async () => {
    _mockTranscript = "   ";
    try {
      render(<OnboardingFlow />);
      await advanceToStep3();

      const textarea = screen.getByLabelText(/your notes/i) as HTMLTextAreaElement;
      fireEvent.change(textarea, { target: { value: "Initial text" } });

      fireEvent.click(screen.getByTestId("voice-record-btn"));
      expect(textarea.value).toBe("Initial text");
    } finally {
      _mockTranscript = "spoken transcript text";
    }
  });
});

// ── Draft autosave (AC: 5) ────────────────────────────────────────────────────

describe("OnboardingFlow -- Draft autosave (AC: 5)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
    // Clear localStorage before each test
    Object.keys(_localStorage).forEach((k) => delete (_localStorage as Record<string, string>)[k]);
  });

  it("shows restore banner when saved draft exists and textarea is empty", async () => {
    // Pre-populate localStorage with a draft
    _localStorage["onboarding_brain_dump_draft"] = JSON.stringify({
      text: "My saved draft content",
      savedAt: Date.now(),
    });

    render(<OnboardingFlow />);
    await advanceToStep3();

    await waitFor(() => {
      expect(screen.getByText(/saved notes/i)).toBeInTheDocument();
    });
  });

  it("restoring draft populates the textarea", async () => {
    _localStorage["onboarding_brain_dump_draft"] = JSON.stringify({
      text: "My saved draft content",
      savedAt: Date.now(),
    });

    render(<OnboardingFlow />);
    await advanceToStep3();

    await waitFor(() => screen.getByText(/saved notes/i));
    // Exact name: the dismiss button's label also contains "restore".
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));

    await waitFor(() => {
      const textarea = screen.getByLabelText(/your notes/i) as HTMLTextAreaElement;
      expect(textarea.value).toBe("My saved draft content");
    });
  });

  it("dismissing restore banner hides it without populating textarea", async () => {
    _localStorage["onboarding_brain_dump_draft"] = JSON.stringify({
      text: "My saved draft",
      savedAt: Date.now(),
    });

    render(<OnboardingFlow />);
    await advanceToStep3();

    await waitFor(() => screen.getByText(/saved notes/i));
    fireEvent.click(screen.getByRole("button", { name: /dismiss/i }));

    expect(screen.queryByText(/saved notes/i)).toBeNull();
    const textarea = screen.getByLabelText(/your notes/i) as HTMLTextAreaElement;
    expect(textarea.value).toBe("");
  });

  it("a debounced save pending at submit does not write the cleared draft back", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4(); // types the brain dump, then submits within the 600ms debounce
    expect(_localStorage["onboarding_brain_dump_draft"]).toBeUndefined();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 700));
    });
    expect(_localStorage["onboarding_brain_dump_draft"]).toBeUndefined();
  });

  it("expired draft is not restored (older than 7 days)", async () => {
    const eightDaysAgo = Date.now() - 8 * 24 * 60 * 60 * 1000;
    _localStorage["onboarding_brain_dump_draft"] = JSON.stringify({
      text: "Old draft",
      savedAt: eightDaysAgo,
    });

    render(<OnboardingFlow />);
    await advanceToStep3();

    // Banner should NOT appear
    expect(screen.queryByText(/saved notes/i)).toBeNull();
  });
});

// ── Scrape failure explanation (AC: 3) ────────────────────────────────────────

describe("OnboardingFlow -- Step 2 scrape failure explanation (AC: 3)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
    _mockJob = null;
  });

  afterEach(() => {
    _mockJob = null;
  });

  it("says Building the brand voice once the job is running", async () => {
    _mockJob = { status: "in_progress" };
    vi.mocked(clientsApi.create).mockResolvedValue({ id: "client-1", name: "Test", job_id: "job-1" } as never);

    render(<OnboardingFlow />);
    fireEvent.change(screen.getByLabelText(/client name/i), { target: { value: "Test" } });
    fireEvent.change(screen.getByLabelText(/website url/i), { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    expect(await screen.findByRole("status")).toHaveTextContent("Building the brand voice...");
  });

  it("shows reading progress as a status with a spinner while the job runs", async () => {
    _mockJob = { status: "pending" };
    vi.mocked(clientsApi.create).mockResolvedValue({
      id: "client-1",
      name: "Test",
      job_id: "job-1",
    } as never);

    render(<OnboardingFlow />);
    fireEvent.change(screen.getByLabelText(/client name/i), { target: { value: "Test" } });
    fireEvent.change(screen.getByLabelText(/website url/i), { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    const progress = await screen.findByText(/Reading https:\/\/example\.com/);
    expect(progress).toHaveAttribute("role", "status");
    const spinner = progress.querySelector("svg")!;
    expect(spinner).toHaveAttribute("aria-hidden", "true");
    expect(spinner.getAttribute("class")).toContain("motion-safe:animate-spin");
  });

  it("shows no_content explanation copy above questionnaire", async () => {
    // Set _mockJob BEFORE render so the mock is active when Step2Content mounts.
    // The job returned by useJobStatus drives the questionnaire view.
    _mockJob = { status: "failed", error_details: "no_content" };

    vi.mocked(clientsApi.create).mockResolvedValue({
      id: "client-1",
      name: "Test",
      job_id: "job-1",
    } as never);

    render(<OnboardingFlow />);

    fireEvent.change(screen.getByLabelText(/client name/i), {
      target: { value: "Test" },
    });
    fireEvent.change(screen.getByLabelText(/website url/i), {
      target: { value: "https://example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    await waitFor(() => {
      // The no_content copy should appear above the questionnaire
      expect(
        screen.getByText(/could not read enough text from your site/i)
      ).toBeInTheDocument();
    });
  });

  it("shows generic scrape failure copy for non-no_content errors", async () => {
    _mockJob = { status: "failed", error_details: "scrape_timeout" };

    vi.mocked(clientsApi.create).mockResolvedValue({
      id: "client-1",
      name: "Test",
      job_id: "job-1",
    } as never);

    render(<OnboardingFlow />);

    fireEvent.change(screen.getByLabelText(/client name/i), {
      target: { value: "Test" },
    });
    fireEvent.change(screen.getByLabelText(/website url/i), {
      target: { value: "https://example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/could not finish reading your site/i)
      ).toBeInTheDocument();
    });
  });
});

// ── OAuth return with Step 4 (AC: 6) ─────────────────────────────────────────

describe("OnboardingFlow -- OAuth return to Step 4 (AC: 6)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  afterEach(() => {
    // Reset URL to no search params
    window.history.replaceState({}, "", "/onboarding");
    Object.keys(_sessionStorage).forEach((k) => delete (_sessionStorage as Record<string, string>)[k]);
  });

  it("resumes at Step 4 on OAuth success return with client id", async () => {
    _sessionStorage["onboarding_client_id"] = "client-from-oauth";
    _sessionStorage["onboarding_campaign_id"] = "campaign-123";
    _sessionStorage["onboarding_job_id"] = "job-456";
    window.history.replaceState({}, "", "/onboarding?success=true");

    render(<OnboardingFlow />);

    await waitFor(() => {
      expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument();
    });
  });

  it("resumes at Step 4 on OAuth error return and shows error", async () => {
    _sessionStorage["onboarding_client_id"] = "client-from-oauth";
    window.history.replaceState({}, "", "/onboarding?error=Authorization+failed");

    render(<OnboardingFlow />);

    await waitFor(() => {
      expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument();
    });
    // The error from OAuth should be displayed
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("after OAuth return, completeOnboarding fires on skip (invariant)", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    _sessionStorage["onboarding_client_id"] = "client-from-oauth";
    window.history.replaceState({}, "", "/onboarding?success=true");

    render(<OnboardingFlow />);

    await waitFor(() => screen.getByText(/publish what you just made/i));

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));

    await waitFor(() => {
      expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
    });
  });
});

// ── Step persistence (AC: 1) ──────────────────────────────────────────────────

describe("OnboardingFlow -- Step persistence (AC: 1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("persists Step 2 (the resume target) after Step 1 completion", async () => {
    vi.mocked(clientsApi.create).mockResolvedValue({
      id: "client-1",
      name: "Test",
      job_id: null,
    } as never);

    render(<OnboardingFlow />);

    fireEvent.change(screen.getByLabelText(/client name/i), {
      target: { value: "Test" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    await waitFor(() => {
      expect(authApi.patchOnboardingStep).toHaveBeenCalledWith(2);
    });
    // Never persists the finished step: a reload would reopen the client form.
    expect(authApi.patchOnboardingStep).not.toHaveBeenCalledWith(1);
  });

  it("persists Step 3 after Step 2 skip", async () => {
    render(<OnboardingFlow />);
    await advanceToStep2();

    fireEvent.click(screen.getByRole("button", { name: "Skip this step" }));

    await waitFor(() => {
      expect(authApi.patchOnboardingStep).toHaveBeenCalledWith(3);
    });
  });

  it("persists Step 4 after the notes create the campaign", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();
    expect(authApi.patchOnboardingStep).toHaveBeenCalledWith(4);
  });
});

// ── Resume from saved step + voice proof (AC: 1, 2) ─────────────────────────────

const READY_BVP = {
  tone: ["direct"],
  cadence: { avg_sentence_length: 12, variation_pattern: "" },
  banned_jargon: [],
};

type ListedClient = { id: string; brand_voice_profile_status: string };

function mockQueries({
  clients,
  preview,
}: {
  clients: ListedClient[];
  preview?: { data?: { preview: string }; isLoading?: boolean; isError?: boolean };
}) {
  // Like TanStack Query: the fetch starts once, and isSuccess/data only appear
  // after queryFn has resolved (queryFn is where OnboardingFlow hydrates the client).
  let clientsStarted = false;
  let clientsResolved = false;
  _mockUseQuery.mockImplementation((opts: { queryKey: unknown[]; queryFn?: () => Promise<unknown> }) => {
    const key = opts.queryKey?.[0];
    if (key === "clients-onboarding") {
      vi.mocked(clientsApi.list).mockResolvedValue({ clients, plan_at_limit: false } as never);
      if (!clientsStarted && opts.queryFn) {
        clientsStarted = true;
        Promise.resolve()
          .then(() => opts.queryFn!())
          .then(() => {
            clientsResolved = true;
          });
      }
      return clientsResolved
        ? { isSuccess: true, isError: false, data: { clients } }
        : { isSuccess: false, isError: false, data: undefined };
    }
    if (key === "voice-preview") {
      return { data: undefined, isLoading: false, isError: false, ...preview };
    }
    return { data: { items: [] }, isLoading: false, isError: false };
  });
}

describe("OnboardingFlow -- Resume at saved step (AC: 1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
    for (const k of Object.keys(_localStorage)) delete _localStorage[k];
  });
  afterEach(() => {
    _mockUseQuery.mockReset();
    _mockUseQuery.mockReturnValue(DEFAULT_QUERY);
  });

  it("resumes at Step 3 (notes) with the existing client", async () => {
    mockQueries({ clients: [{ id: "client-1", brand_voice_profile_status: "incomplete" }] });
    render(<OnboardingFlow initialStep={3} />);
    expect(await screen.findByLabelText(/your notes/i)).toBeInTheDocument();
  });

  it("falls back to Step 1 when the saved step needs a client and none exists", async () => {
    mockQueries({ clients: [] });
    const { rerender } = render(<OnboardingFlow initialStep={3} />);
    // Let the clients fetch settle, then re-render as TanStack Query would.
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    rerender(<OnboardingFlow initialStep={3} />);
    expect(await screen.findByLabelText(/client name/i)).toBeInTheDocument();
  });

  it("ignores an out-of-range saved step", () => {
    mockQueries({ clients: [] });
    render(<OnboardingFlow initialStep={9} />);
    expect(screen.getByLabelText(/client name/i)).toBeInTheDocument();
  });

  it("resumes Step 2 for a client without a profile at the questionnaire", async () => {
    mockQueries({ clients: [{ id: "client-1", brand_voice_profile_status: "incomplete" }] });
    render(<OnboardingFlow initialStep={2} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Your brand voice" })).toBeInTheDocument();
    expect(screen.queryByText(/client name/i)).not.toBeInTheDocument();
  });

  it("prefers the client this onboarding run created over the last listed one", async () => {
    _localStorage["onboarding_resume_client_id"] = "client-a";
    vi.mocked(clientsApi.get).mockResolvedValue({ id: "client-a", brand_voice_profile: READY_BVP } as never);
    mockQueries({
      clients: [
        { id: "client-a", brand_voice_profile_status: "ready" },
        { id: "client-z", brand_voice_profile_status: "incomplete" },
      ],
      preview: { data: { preview: "Plan the week in your words." } },
    });
    render(<OnboardingFlow initialStep={2} />);
    await waitFor(() => expect(clientsApi.get).toHaveBeenCalledWith("client-a"));
  });

  it("resumes Step 2 with an extracted profile at the review, showing the voice proof", async () => {
    vi.mocked(clientsApi.get).mockResolvedValue({ id: "client-1", brand_voice_profile: READY_BVP } as never);
    mockQueries({
      clients: [{ id: "client-1", brand_voice_profile_status: "ready" }],
      preview: { data: { preview: "Plan the week in your words." } },
    });
    render(<OnboardingFlow initialStep={2} />);
    expect(await screen.findByRole("button", { name: /confirm brand voice/i })).toBeInTheDocument();
    expect(screen.getByText("This is how PersonPress will sound as you")).toBeInTheDocument();
    expect(screen.getByText(/Plan the week in your words\./)).toBeInTheDocument();
  });

  it("hides the voice proof silently when the preview fails", async () => {
    vi.mocked(clientsApi.get).mockResolvedValue({ id: "client-1", brand_voice_profile: READY_BVP } as never);
    mockQueries({
      clients: [{ id: "client-1", brand_voice_profile_status: "ready" }],
      preview: { isError: true },
    });
    render(<OnboardingFlow initialStep={2} />);
    expect(await screen.findByRole("button", { name: /confirm brand voice/i })).toBeInTheDocument();
    expect(screen.queryByText("This is how PersonPress will sound as you")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the shimmer skeleton while the preview loads", async () => {
    vi.mocked(clientsApi.get).mockResolvedValue({ id: "client-1", brand_voice_profile: READY_BVP } as never);
    mockQueries({
      clients: [{ id: "client-1", brand_voice_profile_status: "ready" }],
      preview: { isLoading: true },
    });
    render(<OnboardingFlow initialStep={2} />);
    expect(await screen.findByLabelText("Loading voice preview")).toBeInTheDocument();
  });
});


// ── s35: indicator, headings, Back, skips and Finish later ────────────────────


describe("OnboardingFlow -- s35 step 2 shell", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("shows 2 of 4, the heading, Back, Skip this step and Finish later", async () => {
    render(<OnboardingFlow />);
    await advanceToStep2();

    expect(screen.getByText("2 of 4")).toBeInTheDocument();
    expect(screen.getByText("Brand voice").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("heading", { level: 1, name: "Your brand voice" })).toBeInTheDocument();
    expect(screen.getByText("Answer a few questions so PersonPress can write like you.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Skip this step" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Finish later" })).toHaveLength(1);
  });

  it("hides the questionnaire's own step counter but keeps its Next", async () => {
    render(<OnboardingFlow />);
    await advanceToStep2();

    expect(screen.queryByText(/Step \d of 3/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeInTheDocument();
  });

  it("moves focus to the H1 when the step changes", async () => {
    render(<OnboardingFlow />);
    await advanceToStep2();
    expect(screen.getByRole("heading", { level: 1, name: "Your brand voice" })).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "Skip this step" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1, name: "What's on your mind this week?" })).toHaveFocus()
    );
  });

  it("Finish later on step 2 completes onboarding and opens the Dashboard nudge", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);
    await advanceToStep2();

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/dashboard?nudge=true"));
    expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
  });

  it("keeps the user on the step with an alert when completing fails", async () => {
    vi.mocked(authApi.completeOnboarding).mockRejectedValue(new Error("network"));
    render(<OnboardingFlow />);
    await advanceToStep2();

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    expect(await screen.findByText("Your progress was not saved. Try again.")).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

describe("OnboardingFlow -- s35 Back", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("Back to step 1 shows the created Client and Continue, never a second create", async () => {
    render(<OnboardingFlow />);
    fireEvent.change(screen.getByLabelText(/website url/i), { target: { value: "https://acme.test" } });
    await advanceToStep2();

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Who are you writing for?" })).toBeInTheDocument();
    expect(screen.getByText("Test")).toBeInTheDocument();
    expect(screen.getByText("https://acme.test")).toBeInTheDocument();
    expect(screen.queryByLabelText(/client name/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Your brand voice" })).toBeInTheDocument();
    expect(clientsApi.create).toHaveBeenCalledOnce();
  });

  it("Back from step 4 keeps the notes, and Continue does not write a second Campaign", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    const notes = (await screen.findByLabelText(/your notes/i)) as HTMLTextAreaElement;
    expect(notes.value).toBe(BRAIN_DUMP_25);

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText(/publish what you just made/i)).toBeInTheDocument();
    expect(campaignsApi.create).toHaveBeenCalledOnce();
  });

  it("Back from step 3 returns to step 2", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Your brand voice" })).toBeInTheDocument();
  });

  it("Skip this step on step 3 opens step 4 without completing onboarding", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.click(screen.getByRole("button", { name: "Skip this step" }));
    expect(await screen.findByText(/publish what you just made/i)).toBeInTheDocument();
    expect(screen.getByText("4 of 4")).toBeInTheDocument();
    expect(authApi.completeOnboarding).not.toHaveBeenCalled();
    // Step 4 is last: Finish later only, no skip.
    expect(screen.queryByRole("button", { name: "Skip this step" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Finish later" })).toHaveLength(1);
  });
});

describe("OnboardingFlow with a page to return to", () => {
  const RETURN = "/account/ai-agents?app=cursor";

  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it.each([
    ["step 2", advanceToStep2],
    ["step 3", advanceToStep3],
    ["step 4 with a Campaign", advanceToStep4],
  ])("ends there from %s", async (_name, advance) => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow returnPath={RETURN} />);
    await advance();
    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledExactlyOnceWith(RETURN));
  });
});

describe("OnboardingFlow -- s35 step 1 Finish later", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _activeClientId = null;
  });

  it("shows 1 of 4, the heading and the body", () => {
    render(<OnboardingFlow />);
    expect(screen.getByText("1 of 4")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Who are you writing for?" })).toBeInTheDocument();
    expect(screen.getByText("A Client is the brand you publish for. Start with yours.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skip this step" })).not.toBeInTheDocument();
  });

  it("creates a default Client from the email prefix, completes and opens the Dashboard", async () => {
    vi.mocked(accountApi.getMe).mockResolvedValue({ email: "jane.doe@example.com", has_password: true });
    vi.mocked(clientsApi.create).mockResolvedValue({ id: "client-9", name: "jane.doe", website_url: null } as never);
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/dashboard"));
    expect(clientsApi.create).toHaveBeenCalledWith({ name: "jane.doe" });
    expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
  });

  it("names the Client My brand when the address cannot be read", async () => {
    vi.mocked(accountApi.getMe).mockRejectedValue(new Error("offline"));
    vi.mocked(clientsApi.create).mockResolvedValue({ id: "client-9", name: "My brand", website_url: null } as never);
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(clientsApi.create).toHaveBeenCalledWith({ name: "My brand" }));
  });

  it("stays on step 1 with an alert when creating the Client fails", async () => {
    vi.mocked(accountApi.getMe).mockResolvedValue({ email: "jane@example.com", has_password: true });
    vi.mocked(clientsApi.create).mockRejectedValue(new Error("boom"));
    render(<OnboardingFlow />);

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The Client was not created. Try again.");
    expect(authApi.completeOnboarding).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/client name/i)).toBeInTheDocument();
  });

  it.each([
    ["CLIENT_LIMIT_REACHED", 400, "You have reached the Client limit on your plan."],
    ["PAYMENT_DUE", 403, "Your last payment did not go through."],
    ["PLAN_CANCELED", 403, "Your plan is canceled."],
    ["TRIAL_EXPIRED", 403, "Your trial has ended."],
  ])("on a %s refusal still completes onboarding, then opens the plans", async (code, status, message) => {
    vi.mocked(accountApi.getMe).mockResolvedValue({ email: "jane@example.com", has_password: true });
    vi.mocked(clientsApi.create).mockRejectedValue(new APIError(message, code, status));
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/account#choose-plan"));
    expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
    expect(screen.getByRole("alert")).toHaveTextContent(message);
  });

  it("keeps the refusal and See plans when completing fails after a refusal", async () => {
    vi.mocked(accountApi.getMe).mockResolvedValue({ email: "jane@example.com", has_password: true });
    vi.mocked(clientsApi.create).mockRejectedValue(new APIError("Your trial has ended.", "TRIAL_EXPIRED", 403));
    vi.mocked(authApi.completeOnboarding).mockRejectedValueOnce(new Error("network"));
    render(<OnboardingFlow />);

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    expect(await screen.findByText("Your progress was not saved. Try again.")).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();

    // See plans completes onboarding first, then navigates.
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    fireEvent.click(screen.getByRole("button", { name: "See plans" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/account#choose-plan"));
    expect(authApi.completeOnboarding).toHaveBeenCalledTimes(2);
  });

  it("See plans after a refused create completes onboarding before opening the plans", async () => {
    vi.mocked(clientsApi.create).mockRejectedValue(
      new APIError("You have reached the Client limit on your plan.", "CLIENT_LIMIT_REACHED", 400)
    );
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);
    fireEvent.change(screen.getByLabelText(/client name/i), { target: { value: "Acme" } });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    const seePlans = await screen.findByRole("button", { name: "See plans" });
    expect(authApi.completeOnboarding).not.toHaveBeenCalled();
    fireEvent.click(seePlans);
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/account#choose-plan"));
    expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
    expect(vi.mocked(authApi.completeOnboarding).mock.invocationCallOrder[0]).toBeLessThan(
      mockPush.mock.invocationCallOrder[0]
    );
  });

  it("waits for the clients query before creating a default Client", () => {
    _mockUseQuery.mockReturnValue({ data: undefined, isLoading: true, isError: false, isSuccess: false });
    try {
      render(<OnboardingFlow />);
      const finish = screen.getByRole("button", { name: "Finish later" });
      expect(finish).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(finish);
      expect(accountApi.getMe).not.toHaveBeenCalled();
      expect(clientsApi.create).not.toHaveBeenCalled();
    } finally {
      _mockUseQuery.mockReturnValue(DEFAULT_QUERY);
    }
  });

  it("stays on step 1 with an alert when the clients query failed, creating nothing", async () => {
    _mockUseQuery.mockReturnValue({ data: undefined, isLoading: false, isError: true, isSuccess: false });
    try {
      render(<OnboardingFlow />);
      fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/Your Clients did not load/);
      expect(clientsApi.create).not.toHaveBeenCalled();
      expect(authApi.completeOnboarding).not.toHaveBeenCalled();
      expect(mockPush).not.toHaveBeenCalled();
    } finally {
      _mockUseQuery.mockReturnValue(DEFAULT_QUERY);
    }
  });

  it("does not create a second Client when one exists (Back from step 2)", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);
    render(<OnboardingFlow />);
    await advanceToStep2();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await screen.findByRole("button", { name: "Continue" });

    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/dashboard"));
    expect(clientsApi.create).toHaveBeenCalledOnce();
    expect(accountApi.getMe).not.toHaveBeenCalled();
  });
});
