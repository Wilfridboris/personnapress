import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { OnboardingFlow } from "@/components/onboarding/OnboardingFlow";

// Mock next/navigation
const mockPush = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));

// Mock APIs
vi.mock("@/lib/api", () => ({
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
let _mockUseQuery = vi.fn().mockReturnValue({ data: { items: [] }, isLoading: false, isError: false });
vi.mock("@tanstack/react-query", () => ({
  useQuery: (...args: unknown[]) => _mockUseQuery(...args),
  useQueryClient: vi.fn().mockReturnValue({ invalidateQueries: vi.fn() }),
}));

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

import { authApi, clientsApi, campaignsApi } from "@/lib/api";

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

  await waitFor(() => expect(screen.getByText(/voice setup/i)).toBeInTheDocument());
}

async function advanceToStep3() {
  await advanceToStep2();
  // Skip step 2
  fireEvent.click(screen.getByRole("button", { name: /skip/i }));
  // Wait for step 3 (brain dump -- new position)
  await waitFor(() => expect(screen.getByLabelText(/brain dump/i)).toBeInTheDocument());
}

async function advanceToStep4() {
  vi.mocked(campaignsApi.create).mockResolvedValue({
    campaign_id: "c1",
    job_id: "j1",
  } as never);

  await advanceToStep3();

  fireEvent.change(screen.getByLabelText(/brain dump/i), {
    target: { value: BRAIN_DUMP_25 },
  });

  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: /generate my first campaign/i }));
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

  it("Step 3 renders brain dump textarea", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    expect(screen.getByLabelText(/brain dump/i)).toBeInTheDocument();
  });

  it("Step 3 shows ProgressIndicator at step 3", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    // ProgressIndicator now shows labeled steps; "Write content" should be current
    expect(screen.getByText(/write content/i)).toBeInTheDocument();
  });

  it("Step 4 shows platform connection after brain dump submit", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();

    expect(screen.getByText(/publish what you just made/i)).toBeInTheDocument();
  });

  it("completeOnboarding is NOT called at Step 3 brain dump submit", async () => {
    render(<OnboardingFlow />);
    await advanceToStep4();

    // completeOnboarding must NOT have been called during brain dump step
    expect(authApi.completeOnboarding).not.toHaveBeenCalled();
  });

  it("completeOnboarding IS called when Step 4 skip is clicked", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep4();

    fireEvent.click(screen.getByRole("button", { name: /connect a platform later/i }));

    await waitFor(() => {
      expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
    });
  });

  it("after skip-step4, navigates to campaign page when campaign exists", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep4();

    fireEvent.click(screen.getByRole("button", { name: /connect a platform later/i }));

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith("/campaigns/c1?job_id=j1");
    });
  });

  it("skip from Step 3 (brain dump) calls completeOnboarding and navigates to /dashboard with nudge", async () => {
    vi.mocked(authApi.completeOnboarding).mockResolvedValue(undefined as never);

    render(<OnboardingFlow />);
    await advanceToStep3();

    fireEvent.click(screen.getByRole("button", { name: /write my first draft later/i }));

    await waitFor(() => {
      expect(authApi.completeOnboarding).toHaveBeenCalledOnce();
      expect(mockPush).toHaveBeenCalledWith("/dashboard?nudge=true");
    });
  });
});

// ── Brain dump submit (AC: 6, formerly Step 4 tests) ─────────────────────────

describe("OnboardingFlow -- Step 3 brain dump submit", () => {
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

    fireEvent.change(screen.getByLabelText(/brain dump/i), {
      target: { value: BRAIN_DUMP_25 },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /generate my first campaign/i }));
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

    fireEvent.change(screen.getByLabelText(/brain dump/i), {
      target: { value: BRAIN_DUMP_25 },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /generate my first campaign/i }));
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Could not start generation.*Campaign limit reached/i
      );
    });
    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/brain dump/i)).toBeInTheDocument();
  });

  it("disables generate button when brain dump is below minimum length", async () => {
    render(<OnboardingFlow />);
    await advanceToStep3();

    const generateButton = screen.getByRole("button", { name: /generate my first campaign/i });
    expect(generateButton).toBeDisabled();
  });
});

// ── Voice recording in brain dump step (AC: 4) ────────────────────────────────

describe("OnboardingFlow -- Voice recording in brain dump (AC: 4)", () => {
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
    fireEvent.change(screen.getByLabelText(/brain dump/i), {
      target: { value: "Initial text" },
    });

    // Simulate voice transcript
    fireEvent.click(screen.getByTestId("voice-record-btn"));

    await waitFor(() => {
      const textarea = screen.getByLabelText(/brain dump/i) as HTMLTextAreaElement;
      expect(textarea.value).toContain("spoken transcript text");
    });
  });

  it("empty transcript is not appended (20-7 guard)", async () => {
    _mockTranscript = "   ";
    try {
      render(<OnboardingFlow />);
      await advanceToStep3();

      const textarea = screen.getByLabelText(/brain dump/i) as HTMLTextAreaElement;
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
      expect(screen.getByText(/saved draft/i)).toBeInTheDocument();
    });
  });

  it("restoring draft populates the textarea", async () => {
    _localStorage["onboarding_brain_dump_draft"] = JSON.stringify({
      text: "My saved draft content",
      savedAt: Date.now(),
    });

    render(<OnboardingFlow />);
    await advanceToStep3();

    await waitFor(() => screen.getByText(/saved draft/i));
    // Exact name: the dismiss button's label also contains "restore".
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));

    await waitFor(() => {
      const textarea = screen.getByLabelText(/brain dump/i) as HTMLTextAreaElement;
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

    await waitFor(() => screen.getByText(/saved draft/i));
    fireEvent.click(screen.getByRole("button", { name: /dismiss/i }));

    expect(screen.queryByText(/saved draft/i)).toBeNull();
    const textarea = screen.getByLabelText(/brain dump/i) as HTMLTextAreaElement;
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
    expect(screen.queryByText(/saved draft/i)).toBeNull();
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

  it("shows scraping progress as a status with a spinner while the job runs", async () => {
    _mockJob = { status: "in_progress" };
    vi.mocked(clientsApi.create).mockResolvedValue({
      id: "client-1",
      name: "Test",
      job_id: "job-1",
    } as never);

    render(<OnboardingFlow />);
    fireEvent.change(screen.getByLabelText(/client name/i), { target: { value: "Test" } });
    fireEvent.change(screen.getByLabelText(/website url/i), { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: /create client/i }));

    const progress = await screen.findByText(/Scraping/);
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
        screen.getByText(/could not finish analyzing your site/i)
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

    fireEvent.click(screen.getByRole("button", { name: /connect a platform later/i }));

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

    fireEvent.click(screen.getByRole("button", { name: /skip/i }));

    await waitFor(() => {
      expect(authApi.patchOnboardingStep).toHaveBeenCalledWith(3);
    });
  });

  it("persists Step 4 after the brain dump creates the campaign", async () => {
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
    _mockUseQuery.mockReturnValue({ data: { items: [] }, isLoading: false, isError: false });
  });

  it("resumes at Step 3 (brain dump) with the existing client", async () => {
    mockQueries({ clients: [{ id: "client-1", brand_voice_profile_status: "incomplete" }] });
    render(<OnboardingFlow initialStep={3} />);
    expect(await screen.findByLabelText(/brain dump/i)).toBeInTheDocument();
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
    expect(await screen.findByText(/voice setup/i)).toBeInTheDocument();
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
    expect(await screen.findByRole("button", { name: /confirm profile/i })).toBeInTheDocument();
    expect(screen.getByText("This is how PersonnaPress will sound as you")).toBeInTheDocument();
    expect(screen.getByText(/Plan the week in your words\./)).toBeInTheDocument();
  });

  it("hides the voice proof silently when the preview fails", async () => {
    vi.mocked(clientsApi.get).mockResolvedValue({ id: "client-1", brand_voice_profile: READY_BVP } as never);
    mockQueries({
      clients: [{ id: "client-1", brand_voice_profile_status: "ready" }],
      preview: { isError: true },
    });
    render(<OnboardingFlow initialStep={2} />);
    expect(await screen.findByRole("button", { name: /confirm profile/i })).toBeInTheDocument();
    expect(screen.queryByText("This is how PersonnaPress will sound as you")).not.toBeInTheDocument();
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

