import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  formatSeconds,
  PauseCleanupControl,
  pauseCleanupLine,
} from "@/components/clipping/PauseCleanupControl";
import { APIError, fetchAPI } from "@/lib/api";
import { pauseCleanupApi, type Clip, type PauseCleanupApi } from "@/lib/clipping/clipsApi";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    status: "accepted",
    origin: "suggested",
    start_seconds: 0,
    end_seconds: 20,
    duration_seconds: 20,
    effective_duration_seconds: 20,
    removed_seconds: 0,
    title: "A moment",
    hook: null,
    score: 80,
    reason: null,
    keep_segments: null,
    pause_threshold: null,
    crop: null,
    captions: null,
    export_state: null,
    export_stale: false,
    export: null,
    video_media_item_id: null,
    campaign_id: null,
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-11-30T12:00:00Z",
    ...over,
  };
}

const ON = clip({
  keep_segments: [
    [0, 8.48],
    [10.32, 20],
  ],
  pause_threshold: 0.6,
  effective_duration_seconds: 18.16,
  removed_seconds: 1.84,
  updated_at: "2026-11-30T12:01:00Z",
});

function fakeApi(over: Partial<PauseCleanupApi> = {}): PauseCleanupApi {
  return {
    enablePauseCleanup: vi.fn(async (_c, _r, _id, t: number) => ({ ...ON, pause_threshold: t })),
    disablePauseCleanup: vi.fn(async () => clip({ updated_at: "2026-11-30T12:02:00Z" })),
    ...over,
  };
}

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("pause cleanup helpers", () => {
  it("formats short and long durations plainly", () => {
    expect(formatSeconds(1.84)).toBe("1.8 s");
    expect(formatSeconds(72.46)).toBe("1 min 12.5 s");
    expect(formatSeconds(-1)).toBe("0.0 s");
  });

  it("describes each state in one line without dashes", () => {
    const lines = [pauseCleanupLine(clip()), pauseCleanupLine(ON), pauseCleanupLine({ ...ON, removed_seconds: 0 })];
    expect(lines).toEqual([
      "Pause cleanup is off. Clip length 20.0 s.",
      "Removed 1.8 s of pauses. Clip length 18.2 s.",
      "No pauses longer than 0.6 s in this clip. Clip length 18.2 s.",
    ]);
    for (const l of lines) expect(l).not.toMatch(/—|--|!/);
  });

  it("calls the pause cleanup routes", async () => {
    await pauseCleanupApi.enablePauseCleanup("cl 1", "r1", "c1", 0.8);
    expect(fetchAPI).toHaveBeenLastCalledWith("/clients/cl%201/recordings/r1/clips/c1/pause-cleanup", {
      method: "PUT",
      body: JSON.stringify({ threshold_seconds: 0.8 }),
    });
    await pauseCleanupApi.disablePauseCleanup("cl1", "r1", "c1");
    expect(fetchAPI).toHaveBeenLastCalledWith("/clients/cl1/recordings/r1/clips/c1/pause-cleanup", {
      method: "DELETE",
    });
  });
});

describe("PauseCleanupControl", () => {
  it("turns cleanup on and reports the time removed", async () => {
    const api = fakeApi();
    const onChange = vi.fn();
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={clip()} api={api} onChange={onChange} />);
    const toggle = screen.getByRole("switch", { name: "Remove pauses" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("status")).toHaveTextContent("Pause cleanup is off. Clip length 20.0 s.");
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Removed 1.8 s of pauses."));
    expect(api.enablePauseCleanup).toHaveBeenCalledWith("cl1", "r1", "c1", 0.6);
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ pause_threshold: 0.6 }));
  });

  it("saves the threshold once after the last step", async () => {
    vi.useFakeTimers();
    const api = fakeApi();
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={api} debounceMs={400} />);
    const slider = screen.getByRole("slider", { name: "Remove pauses longer than" });
    expect(slider).toHaveAttribute("aria-valuetext", "0.6 seconds");
    expect(slider).toHaveAttribute("min", "0.2");
    expect(slider).toHaveAttribute("max", "3");
    fireEvent.change(slider, { target: { value: "0.7" } });
    fireEvent.change(slider, { target: { value: "0.8" } });
    expect(slider).toHaveAttribute("aria-valuetext", "0.8 seconds");
    expect(api.enablePauseCleanup).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(api.enablePauseCleanup).toHaveBeenCalledTimes(1);
    expect(api.enablePauseCleanup).toHaveBeenCalledWith("cl1", "r1", "c1", 0.8);
  });

  it("turns cleanup off", async () => {
    const api = fakeApi();
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={api} />);
    fireEvent.click(screen.getByRole("switch", { name: "Remove pauses" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Pause cleanup is off."));
    expect(api.disablePauseCleanup).toHaveBeenCalledWith("cl1", "r1", "c1");
  });

  it("shows the server's plain refusal and returns to the saved state", async () => {
    const message = "Removing pauses would make this clip shorter than 15 seconds. Choose a longer pause length or a longer clip.";
    const api = fakeApi({
      enablePauseCleanup: vi.fn(async () => {
        throw new APIError(message, "CLEANUP_TOO_SHORT");
      }),
    });
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={clip()} api={api} />);
    const toggle = screen.getByRole("switch", { name: "Remove pauses" });
    fireEvent.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("status")).toHaveTextContent("Pause cleanup is off.");
  });

  it("uses its own message when the network fails", async () => {
    const api = fakeApi({
      disablePauseCleanup: vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    });
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={api} />);
    fireEvent.click(screen.getByRole("switch", { name: "Remove pauses" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Pause cleanup could not be saved.");
    expect(screen.getByRole("switch", { name: "Remove pauses" })).toHaveAttribute("aria-checked", "true");
  });

  it("runs saves in order and skips one superseded while it waits", async () => {
    let resolveFirst: (c: Clip) => void = () => {};
    const enable = vi
      .fn()
      .mockImplementationOnce(() => new Promise<Clip>((r) => (resolveFirst = r)))
      .mockImplementationOnce(async () => ({ ...ON, pause_threshold: 1.0, removed_seconds: 1.0 }));
    const api = fakeApi({ enablePauseCleanup: enable });
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={clip()} api={api} debounceMs={0} />);
    const toggle = screen.getByRole("switch", { name: "Remove pauses" });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(toggle); // ignored while saving
    fireEvent.change(screen.getByRole("slider"), { target: { value: "1.3" } });
    fireEvent.change(screen.getByRole("slider"), { target: { value: "1" } });
    await waitFor(() => expect(enable).toHaveBeenCalledTimes(1));
    expect(api.disablePauseCleanup).not.toHaveBeenCalled();
    await act(async () => resolveFirst(ON));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Removed 1.0 s of pauses."));
    expect(enable).toHaveBeenCalledTimes(2); // the 1.3 s save was superseded before it was sent
    expect(enable).toHaveBeenLastCalledWith("cl1", "r1", "c1", 1);
  });

  it("lets the pause length be chosen before cleanup is on", async () => {
    const api = fakeApi();
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={clip()} api={api} debounceMs={0} />);
    fireEvent.change(screen.getByRole("slider"), { target: { value: "1.5" } });
    expect(api.enablePauseCleanup).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("switch", { name: "Remove pauses" }));
    await waitFor(() => expect(api.enablePauseCleanup).toHaveBeenCalledWith("cl1", "r1", "c1", 1.5));
  });

  it("does not reset or cancel a pending save when the parent echoes the saved clip", async () => {
    vi.useFakeTimers();
    const api = fakeApi();
    const onChange = vi.fn();
    const { rerender } = render(
      <PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={api} onChange={onChange} debounceMs={300} />,
    );
    fireEvent.change(screen.getByRole("slider"), { target: { value: "0.9" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    const saved = onChange.mock.calls[0][0] as Clip;
    expect(saved.pause_threshold).toBe(0.9);
    fireEvent.change(screen.getByRole("slider"), { target: { value: "1.2" } });
    rerender(
      <PauseCleanupControl clientId="cl1" recordingId="r1" clip={saved} api={api} onChange={onChange} debounceMs={300} />,
    );
    expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", "1.2 seconds");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(api.enablePauseCleanup).toHaveBeenLastCalledWith("cl1", "r1", "c1", 1.2);
  });

  it("follows a clip changed elsewhere, but not its own saved copy", async () => {
    const api = fakeApi();
    const { rerender } = render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={clip()} api={api} />);
    rerender(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={api} />);
    expect(screen.getByRole("switch", { name: "Remove pauses" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("status")).toHaveTextContent("Removed 1.8 s of pauses.");
  });

  it("is keyboard operable with 44px targets", () => {
    render(<PauseCleanupControl clientId="cl1" recordingId="r1" clip={ON} api={fakeApi()} />);
    const toggle = screen.getByRole("switch", { name: "Remove pauses" });
    expect(toggle.tagName).toBe("BUTTON");
    expect(toggle.className).toMatch(/min-h-11/);
    expect(screen.getByRole("slider").className).toMatch(/h-11/);
  });
});
