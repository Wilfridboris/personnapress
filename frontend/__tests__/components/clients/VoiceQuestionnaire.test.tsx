import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const submitQuestionnaire = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({
  clientsApi: { submitQuestionnaire },
}));

import { VoiceQuestionnaire } from "@/components/clients/VoiceQuestionnaire";

// BrainDumpInput restores the scroll position with window.scrollTo, which jsdom lacks.
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;

function goToStep3() {
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(screen.getByText("Step 3 of 3")).toBeInTheDocument();
}

function typeLink(index: number, value: string) {
  fireEvent.change(document.getElementById(`ref-url-${index}`)!, { target: { value } });
}

describe("VoiceQuestionnaire", () => {
  const onJobStarted = vi.fn();

  beforeEach(() => {
    submitQuestionnaire.mockReset();
    onJobStarted.mockReset();
    submitQuestionnaire.mockResolvedValue({ job_id: "job-1" });
  });

  it("labels the skip action as skipping links and submitting", () => {
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    goToStep3();
    expect(screen.getByRole("button", { name: "Skip links and submit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skip this step" })).not.toBeInTheDocument();
  });

  it("skipping submits with no reference links, even when links were typed", async () => {
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    goToStep3();
    typeLink(0, "https://example.com/author");

    fireEvent.click(screen.getByRole("button", { name: "Skip links and submit" }));

    await waitFor(() => expect(onJobStarted).toHaveBeenCalledWith("job-1"));
    expect(submitQuestionnaire).toHaveBeenCalledTimes(1);
    expect(submitQuestionnaire.mock.calls[0][0]).toBe("client-1");
    expect(submitQuestionnaire.mock.calls[0][1]).toMatchObject({ reference_urls: [] });
  });

  it("disables skipping while a submit is pending and submits once", () => {
    submitQuestionnaire.mockReturnValue(new Promise(() => {}));
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    goToStep3();
    const skip = screen.getByRole("button", { name: "Skip links and submit" });

    fireEvent.click(skip);
    expect(skip).toBeDisabled();
    fireEvent.click(skip);

    expect(submitQuestionnaire).toHaveBeenCalledTimes(1);
  });

  it("Submit questionnaire sends the typed links", async () => {
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    goToStep3();
    typeLink(0, "https://example.com/author");
    typeLink(2, "https://example.com/other");

    fireEvent.click(screen.getByRole("button", { name: "Submit questionnaire" }));

    await waitFor(() => expect(onJobStarted).toHaveBeenCalledWith("job-1"));
    expect(submitQuestionnaire.mock.calls[0][1]).toMatchObject({
      reference_urls: ["https://example.com/author", "https://example.com/other"],
    });
  });

  it("shows the submit error when skipping fails", async () => {
    submitQuestionnaire.mockRejectedValue(new Error("Could not start the analysis."));
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    goToStep3();

    fireEvent.click(screen.getByRole("button", { name: "Skip links and submit" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not start the analysis.");
    expect(onJobStarted).not.toHaveBeenCalled();
  });

  it("shows its own step counter by default (Brand voice page)", () => {
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} />);
    expect(screen.getByText("Step 1 of 3")).toBeInTheDocument();
  });

  it("hides the counter inside onboarding and keeps Back and Next", () => {
    render(<VoiceQuestionnaire clientId="client-1" onJobStarted={onJobStarted} showStepCounter={false} />);
    expect(screen.queryByText(/Step \d of 3/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.queryByText(/Step \d of 3/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeInTheDocument();
  });
});
