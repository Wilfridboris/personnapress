import { createElement, type ReactNode } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { monthRange } from "@/lib/calendarEntries";
import type { CampaignListItem } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: { listPaginated: vi.fn() },
}));

const { campaignsApi } = await import("@/lib/api");
const { fetchAllCampaigns, useCalendarCampaigns, useReviewCampaigns, MAX_PAGES } = await import(
  "@/hooks/useCalendarCampaigns"
);

function items(n: number, offset = 0): CampaignListItem[] {
  return Array.from({ length: n }, (_, i) => ({ id: `c${offset + i}` }) as CampaignListItem);
}

function wrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return function QueryWrapper({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client: qc }, children);
  };
}

beforeEach(() => {
  vi.mocked(campaignsApi.listPaginated).mockReset();
});

describe("fetchAllCampaigns", () => {
  it("pages through until every Campaign is loaded (no 100 cap)", async () => {
    vi.mocked(campaignsApi.listPaginated)
      .mockResolvedValueOnce({ items: items(100), total: 230 })
      .mockResolvedValueOnce({ items: items(100, 100), total: 230 })
      .mockResolvedValueOnce({ items: items(30, 200), total: 230 });

    const result = await fetchAllCampaigns({ client_id: "c", from: "a", to: "b" });

    expect(result.items).toHaveLength(230);
    expect(result.truncated).toBe(false);
    expect(campaignsApi.listPaginated).toHaveBeenCalledTimes(3);
    expect(campaignsApi.listPaginated).toHaveBeenNthCalledWith(3, {
      client_id: "c",
      from: "a",
      to: "b",
      page: 3,
      per_page: 100,
    });
  });

  it("keeps each Campaign once when it shows up on two pages", async () => {
    vi.mocked(campaignsApi.listPaginated)
      .mockResolvedValueOnce({ items: items(100), total: 150 })
      .mockResolvedValueOnce({ items: [...items(1, 99), ...items(49, 100)], total: 150 });
    const result = await fetchAllCampaigns({ client_id: "c" });
    expect(result.items).toHaveLength(149);
    expect(new Set(result.items.map((i) => i.id)).size).toBe(149);
  });

  it("stops at an exact multiple of the page size", async () => {
    vi.mocked(campaignsApi.listPaginated).mockResolvedValueOnce({ items: items(100), total: 100 });
    await fetchAllCampaigns({ client_id: "c" });
    expect(campaignsApi.listPaginated).toHaveBeenCalledTimes(1);
  });

  it("stops on an empty page even if the total says more", async () => {
    vi.mocked(campaignsApi.listPaginated)
      .mockResolvedValueOnce({ items: items(100), total: 500 })
      .mockResolvedValueOnce({ items: [], total: 500 });
    const result = await fetchAllCampaigns({ client_id: "c" });
    expect(result.items).toHaveLength(100);
    expect(result.truncated).toBe(false);
  });

  it("reports truncation when the page limit is reached with Campaigns left", async () => {
    let page = 0;
    vi.mocked(campaignsApi.listPaginated).mockImplementation(async () => {
      const offset = page++ * 100;
      return { items: items(100, offset), total: (MAX_PAGES + 5) * 100 };
    });
    const result = await fetchAllCampaigns({ client_id: "c" });
    expect(campaignsApi.listPaginated).toHaveBeenCalledTimes(MAX_PAGES);
    expect(result.truncated).toBe(true);
    expect(result.items).toHaveLength(MAX_PAGES * 100);
  });
});

describe("useCalendarCampaigns", () => {
  it("sends the month's ISO bounds and fetches again when the month changes", async () => {
    vi.mocked(campaignsApi.listPaginated).mockResolvedValue({ items: items(2), total: 2 });
    const { result, rerender } = renderHook(
      ({ month }: { month: number }) => useCalendarCampaigns("client-1", 2026, month),
      { wrapper: wrapper(), initialProps: { month: 5 } },
    );
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(campaignsApi.listPaginated).toHaveBeenLastCalledWith({
      client_id: "client-1",
      ...monthRange(2026, 5),
      page: 1,
      per_page: 100,
    });
    expect(result.current.data?.items).toHaveLength(2);

    rerender({ month: 6 });
    await waitFor(() =>
      expect(campaignsApi.listPaginated).toHaveBeenLastCalledWith({
        client_id: "client-1",
        ...monthRange(2026, 6),
        page: 1,
        per_page: 100,
      }),
    );
    expect(campaignsApi.listPaginated).toHaveBeenCalledTimes(2);
  });

  it("does not fetch without a Client", () => {
    renderHook(() => useCalendarCampaigns(null, 2026, 5), { wrapper: wrapper() });
    expect(campaignsApi.listPaginated).not.toHaveBeenCalled();
  });
});

describe("useReviewCampaigns", () => {
  it("asks for Needs review and Partly published Campaigns of the Client", async () => {
    vi.mocked(campaignsApi.listPaginated).mockResolvedValue({ items: items(1), total: 1 });
    const { result } = renderHook(() => useReviewCampaigns("client-1"), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(campaignsApi.listPaginated).toHaveBeenCalledWith({
      client_id: "client-1",
      status: "needs_review,partially_published",
      page: 1,
      per_page: 100,
    });
  });
});
