/** `?mode=questionnaire` opens the questionnaire, unless a job is running. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { VoiceSetupPage } from "@/components/clients/VoiceSetupPage";
import type { ClientResponse } from "@/lib/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({ clientsApi: {} }));
vi.mock("@/hooks/useJobStatus", () => ({
  useJobStatus: () => ({ job: null }),
}));
vi.mock("@/components/clients/VoiceQuestionnaire", () => ({
  VoiceQuestionnaire: () => <div data-testid="questionnaire" />,
}));
vi.mock("@/components/clients/ExpandedProfileReview", () => ({
  ExpandedProfileReview: () => <div data-testid="review" />,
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
    expect(screen.getByText(/Extracting your voice profile/)).toBeInTheDocument();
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
