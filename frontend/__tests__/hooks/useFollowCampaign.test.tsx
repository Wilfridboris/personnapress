import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { useFollowCampaign } from "@/hooks/useFollowCampaign";
import { campaignsApi } from "@/lib/api";
import { SaveTracker } from "@/lib/saveTracker";
import type { Campaign } from "@/lib/types";

vi.mock("@/lib/api", () => ({ campaignsApi: { get: vi.fn() } }));

const NOW = Date.UTC(2026, 11, 29, 12, 0, 0);
const scheduled = {
  id: "c",
  status: "approved",
  scheduled_at: "2026-12-29T12:01:00",
  publish_job: { id: "j", status: "scheduled", error_details: null, attempt_count: 0 },
} as unknown as Campaign;
const published = { ...scheduled, status: "published", scheduled_at: null, publish_job: null } as Campaign;

function open(campaign: Campaign, closely = false) {
  const qc = new QueryClient();
  const tracker = new SaveTracker();
  const onChanged = vi.fn();
  const view = renderHook(({ shown, closely }) => useFollowCampaign(shown, tracker, onChanged, closely), {
    initialProps: { shown: campaign, closely },
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
  });
  return { ...view, tracker, onChanged };
}
const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const comeBack = () =>
  act(async () => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await vi.advanceTimersByTimeAsync(10);
  });

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  vi.mocked(campaignsApi.get).mockReset();
});
afterEach(() => {
  focusManager.setFocused(undefined);
  vi.useRealTimers();
});

describe("useFollowCampaign", () => {
  it("reads when the time comes, shows the change once, and then stops", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue(published);
    const { rerender, onChanged } = open(scheduled);
    await pass(60_000);
    expect(campaignsApi.get).not.toHaveBeenCalled();
    await pass(6_000);
    expect(campaignsApi.get).toHaveBeenCalledTimes(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
    rerender({ shown: { ...published }, closely: false });
    await pass(10 * 60_000);
    expect(campaignsApi.get).toHaveBeenCalledTimes(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("keeps asking while it is due, and refreshes nothing until something changed", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue({ ...scheduled });
    const { onChanged } = open(scheduled);
    await pass(65_100);
    await pass(30_100);
    expect(vi.mocked(campaignsApi.get).mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("reads on coming back to the tab, also when nothing waits", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue({ ...published, unknown_result_platforms: ["x"] });
    const { onChanged } = open(published);
    await pass(60 * 60_000);
    expect(campaignsApi.get).not.toHaveBeenCalled();
    await comeBack();
    expect(campaignsApi.get).toHaveBeenCalledTimes(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("waits until text is saved, and hands the change over when it cannot be", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue(published);
    const { result, tracker, onChanged } = open(scheduled);
    const flush = async () => false;
    act(() => tracker.set("post", { status: "dirty", flush }));
    await pass(66_000);
    expect(onChanged).not.toHaveBeenCalled();
    expect(result.current.held).toBeNull();
    act(() => tracker.fail("post", flush));
    expect(result.current.held?.status).toBe("published");
    expect(onChanged).not.toHaveBeenCalled();
    act(() => tracker.markSaved("post"));
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("ignores a read that started before the page got a newer Campaign", async () => {
    let answer: (fresh: Campaign) => void = () => {};
    vi.mocked(campaignsApi.get).mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    const { rerender, onChanged } = open(scheduled);
    await comeBack();
    rerender({ shown: { ...published }, closely: false });
    await act(async () => {
      answer(scheduled);
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("looks at once when asked, and closely while a question about it is open", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue({ ...scheduled });
    const { result, rerender, onChanged } = open(scheduled);
    let seen: Campaign | undefined;
    await act(async () => void (seen = await result.current.look()));
    expect(campaignsApi.get).toHaveBeenCalledTimes(1);
    expect(seen?.status).toBe("approved");
    rerender({ shown: scheduled, closely: true });
    vi.mocked(campaignsApi.get).mockResolvedValue(published);
    await pass(2_100);
    expect(result.current.latest.status).toBe("published");
    expect(onChanged).toHaveBeenCalledTimes(1);
    // What the page itself has by then is newer.
    const next = { ...published, unknown_result_platforms: ["x"] };
    rerender({ shown: next, closely: false });
    expect(result.current.latest).toBe(next);
  });

  it("knows no more than the page when the look fails", async () => {
    vi.mocked(campaignsApi.get).mockRejectedValue(new Error("offline"));
    const { result } = open(scheduled);
    let seen: Campaign | undefined;
    await act(async () => void (seen = await result.current.look()));
    expect(seen).toBe(scheduled);
  });
});
