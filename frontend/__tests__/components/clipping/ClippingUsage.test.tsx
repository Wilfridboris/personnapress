import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ClippingUsage } from "@/components/clipping/ClippingUsage";
import { APIError } from "@/lib/api";
import {
  allowanceState,
  formatMinutes,
  formatResetDate,
  limitRefusal,
  type ClippingUsage as Usage,
  type ClippingUsageApi,
} from "@/lib/clipping/usageApi";

const BANNED = /[—]|--|!|[\u{1F300}-\u{1FAFF}]/u;

function usage(over: Partial<Usage> = {}): Usage {
  return {
    plan: "growth",
    plan_label: "Growth plan",
    month: "2026-12-01",
    resets_on: "2027-01-01",
    max_recording_seconds: 10800,
    near_limit_share: 0.8,
    transcription: { limit_seconds: 36000, used_seconds: 7800, reserved_seconds: 0, remaining_seconds: 28200 },
    suggestions: { limit_runs: 20, used_runs: 4, remaining_runs: 16 },
    clients: [
      { client_id: "c1", client_name: "Acme", transcribed_seconds: 7200, recordings: 2, suggestion_runs: 3 },
      { client_id: null, client_name: null, transcribed_seconds: 600, recordings: 1, suggestion_runs: 1 },
    ],
    upgrade_url: "/account#choose-plan",
    ...over,
  };
}

const fake = (value: Usage | Error): ClippingUsageApi => ({
  usage: vi.fn(async () => {
    if (value instanceof Error) throw value;
    return value;
  }),
});

describe("usage helpers", () => {
  it("formats minutes, reset dates and allowance states", () => {
    expect(formatMinutes(0)).toBe("0 minutes");
    expect(formatMinutes(61, true)).toBe("2 minutes");
    expect(formatMinutes(3600)).toBe("1 hour");
    expect(formatMinutes(7500)).toBe("2 hours 5 minutes");
    expect(formatResetDate("2027-01-01")).toBe("1 January 2027");
    expect(formatResetDate("nonsense")).toBe("nonsense");
    expect(allowanceState(10, null)).toBe("unlimited");
    expect(allowanceState(10, 100)).toBe("ok");
    expect(allowanceState(80, 100)).toBe("near");
    expect(allowanceState(100, 100)).toBe("at");
    expect(allowanceState(0, 0)).toBe("at");
  });

  it("reads a plan-limit refusal and ignores other errors", () => {
    const err = new APIError("Over.", "SUGGESTION_LIMIT", 422, { resets_on: "2027-01-01", upgrade_url: "/account#choose-plan" });
    expect(limitRefusal(err)).toEqual({
      code: "SUGGESTION_LIMIT",
      message: "Over.",
      resetsOn: "2027-01-01",
      plan: null,
      upgradeHref: "/account#choose-plan",
    });
    expect(limitRefusal(new APIError("x", "TRANSCRIPTION_LIMIT", 422, { upgrade_url: "https://evil.example" }))?.upgradeHref).toBe(
      "/account#choose-plan",
    );
    expect(limitRefusal(new APIError("x", "AUDIO_NOT_READY", 409))).toBeNull();
    expect(limitRefusal(new Error("x"))).toBeNull();
  });
});

describe("ClippingUsage", () => {
  it("shows minutes and runs as text plus labelled meters, the reset date and the breakdown", async () => {
    render(<ClippingUsage api={fake(usage())} />);
    expect(await screen.findByText("2 hours 10 minutes used of 10 hours, 7 hours 50 minutes left.")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Growth plan. Resets on 1 January 2027.");
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
    const minutes = screen.getByRole("meter", { name: "Transcription time used this month" });
    expect(minutes).toHaveAttribute("max", "36000");
    expect(minutes).toHaveAttribute("value", "7800");
    expect(screen.getByRole("meter", { name: "Clip suggestion runs used this month" })).toHaveAttribute("value", "4");
    expect(screen.getByText("4 of 20 runs used, 16 left.")).toBeInTheDocument();
    expect(screen.getByText("Recordings can be up to 3 hours long on your plan.")).toBeInTheDocument();
    expect(screen.getByText("Acme")).toBeInTheDocument();
    expect(screen.getByText(/2 recordings, 2 hours transcribed/)).toBeInTheDocument();
    expect(screen.getByText("Deleted Clients")).toBeInTheDocument();
    // Comfortable usage on a paid plan: no upgrade push.
    expect(screen.queryByRole("link", { name: "Choose a plan" })).toBeNull();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("says when an allowance is nearly or fully used and links to choose a plan", async () => {
    const near = usage({
      transcription: { limit_seconds: 36000, used_seconds: 27000, reserved_seconds: 2000, remaining_seconds: 7000 },
      suggestions: { limit_runs: 20, used_runs: 20, remaining_runs: 0 },
    });
    const { container } = render(<ClippingUsage api={fake(near)} />);
    expect(await screen.findByText("Nearly used for this month.")).toBeInTheDocument();
    expect(screen.getByText("Used up for this month.")).toBeInTheDocument();
    expect(screen.getByText("Includes 34 minutes held for transcriptions still running.")).toBeInTheDocument();
    expect(container.querySelector('[data-state="near"]')).not.toBeNull();
    expect(container.querySelector('[data-state="at"]')).not.toBeNull();
    const link = screen.getByRole("link", { name: "Choose a plan" });
    expect(link).toHaveAttribute("href", "/account#choose-plan");
    expect(link.className).toContain("min-h-11");
  });

  it("explains a lapsed or unread plan and shows no meter for a zero allowance", async () => {
    const lapsed = usage({
      plan: "lapsed",
      plan_label: "current account",
      transcription: { limit_seconds: 0, used_seconds: 0, reserved_seconds: 0, remaining_seconds: 0 },
      suggestions: { limit_runs: 0, used_runs: 0, remaining_runs: 0 },
      clients: [],
    });
    render(<ClippingUsage api={fake(lapsed)} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your subscription is not active");
    expect(screen.queryByRole("meter")).toBeNull();
    expect(screen.getByRole("link", { name: "Choose a plan" })).toBeInTheDocument();
  });

  it("shows unlimited allowances without a meter", async () => {
    render(
      <ClippingUsage
        api={fake(
          usage({
            transcription: { limit_seconds: null, used_seconds: 600, reserved_seconds: 0, remaining_seconds: null },
            suggestions: { limit_runs: null, used_runs: 1, remaining_runs: null },
          }),
        )}
      />,
    );
    expect(await screen.findByText("10 minutes used. No monthly limit.")).toBeInTheDocument();
    expect(screen.getByText("1 run used. No monthly limit.")).toBeInTheDocument();
    expect(screen.queryByRole("meter")).toBeNull();
  });

  it("offers Check again when usage cannot be loaded, and reloads on refreshKey", async () => {
    const api: ClippingUsageApi = {
      usage: vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(usage()),
    };
    const { rerender } = render(<ClippingUsage api={api} refreshKey={1} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
    const again = screen.getByRole("button", { name: "Check again" });
    expect(again.className).toContain("min-h-11");
    fireEvent.click(again);
    expect(await screen.findByText("4 of 20 runs used, 16 left.")).toBeInTheDocument();
    rerender(<ClippingUsage api={api} refreshKey={2} />);
    await waitFor(() => expect(api.usage).toHaveBeenCalledTimes(3));
  });
});
