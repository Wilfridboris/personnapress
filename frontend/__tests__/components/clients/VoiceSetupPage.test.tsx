/** `?mode=questionnaire` opens the questionnaire, unless a job is running. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { VoiceSetupPage } from "@/components/clients/VoiceSetupPage";
import type { ClientResponse } from "@/lib/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));
const mockIngest = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ clientsApi: { ingest: mockIngest } }));
vi.mock("@/hooks/useJobStatus", () => ({
  useJobStatus: () => ({ job: null }),
}));
vi.mock("@/components/clients/VoiceQuestionnaire", () => ({
  VoiceQuestionnaire: () => <div data-testid="questionnaire" />,
}));
vi.mock("@/components/clients/ExpandedProfileReview", () => ({
  ExpandedProfileReview: ({ onRefresh }: { onRefresh?: () => void }) => (
    <div data-testid="review">
      {onRefresh && (
        <button type="button" onClick={onRefresh}>
          Update brand voice
        </button>
      )}
    </div>
  ),
}));

function makeClient(overrides: Partial<ClientResponse> = {}): ClientResponse {
  return {
    id: "client-abc",
    name: "Acme Inc",
    website_url: "https://acme.com",
    brand_voice_profile: { summary: "test voice", low_confidence: false } as never,
    job_id: null,
    campaign_count: 0,
    voice_samples: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("VoiceSetupPage initial mode", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows the profile review by default when a profile exists", () => {
    render(<VoiceSetupPage client={makeClient()} />);
    expect(screen.getByTestId("review")).toBeInTheDocument();
    expect(screen.queryByTestId("questionnaire")).not.toBeInTheDocument();
  });

  it("opens the questionnaire with mode=questionnaire even when a profile exists", () => {
    render(<VoiceSetupPage client={makeClient()} initialMode="questionnaire" />);
    expect(screen.getByTestId("questionnaire")).toBeInTheDocument();
    expect(screen.queryByTestId("review")).not.toBeInTheDocument();
  });

  it("opens the questionnaire with mode=questionnaire after a failed ingestion", () => {
    render(
      <VoiceSetupPage
        client={makeClient({ brand_voice_profile: null, ingestion_failed: true })}
        initialMode="questionnaire"
      />,
    );
    expect(screen.getByTestId("questionnaire")).toBeInTheDocument();
  });

  it("keeps showing progress when a job is running", () => {
    render(<VoiceSetupPage client={makeClient({ brand_voice_profile: null, job_id: "job-1" })} initialMode="questionnaire" />);
    expect(screen.queryByTestId("questionnaire")).not.toBeInTheDocument();
    const progress = screen.getByText(/Extracting your voice profile/);
    expect(progress).toHaveAttribute("role", "status");
    const spinner = progress.querySelector("svg")!;
    expect(spinner).toHaveAttribute("aria-hidden", "true");
    expect(spinner.getAttribute("class")).toContain("motion-safe:animate-spin");
  });

  it("switches to review when a new profile arrives after the job", () => {
    const { rerender } = render(
      <VoiceSetupPage client={makeClient({ brand_voice_profile: null, job_id: "job-1" })} initialMode="questionnaire" />,
    );
    rerender(
      <VoiceSetupPage
        client={makeClient({ brand_voice_profile: { summary: "new voice" } as never, job_id: null })}
        initialMode="questionnaire"
      />,
    );
    expect(screen.getByTestId("review")).toBeInTheDocument();
  });

  it("keeps the questionnaire when a re-render brings an equal profile", () => {
    const { rerender } = render(<VoiceSetupPage client={makeClient()} initialMode="questionnaire" />);
    rerender(
      <VoiceSetupPage
        client={makeClient({ brand_voice_profile: { summary: "test voice", low_confidence: false } as never })}
        initialMode="questionnaire"
      />,
    );
    expect(screen.getByTestId("questionnaire")).toBeInTheDocument();
    expect(screen.queryByTestId("review")).not.toBeInTheDocument();
  });
});

describe("VoiceSetupPage Update brand voice (Kit 4.4)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("opens the shared dialog that keeps the current brand voice until the new one is ready", () => {
    render(<VoiceSetupPage client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: "Update brand voice" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Update brand voice?" })).toBeInTheDocument();
    expect(
      within(dialog).getByText("Read Acme Inc's website and uploaded files again and rebuild the brand voice.")
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("The current brand voice stays until the new one is ready.")
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/previous profile/i)).not.toBeInTheDocument();
  });

  it("shows the shared error when the update cannot start", async () => {
    mockIngest.mockRejectedValue(new Error("boom"));
    render(<VoiceSetupPage client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: "Update brand voice" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Update brand voice" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Could not start the brand voice update. Try again."
      )
    );
  });
});
