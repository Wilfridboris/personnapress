import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { APIError, articlesApi, campaignsApi } from "@/lib/api";

const ARTICLE = { id: "a1", title: "Spring", status: "hidden", scheduled_at: null };
const fetchMock = vi.fn();

function answer(status: number, body?: unknown) {
  fetchMock.mockResolvedValue(new Response(body === undefined ? null : JSON.stringify(body), { status }));
}

/** The one request that was sent. */
function sent() {
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [address, init] = fetchMock.mock.calls[0] as [string, RequestInit | undefined];
  const url = new URL(address, "http://localhost");
  return {
    method: init?.method ?? "GET",
    path: url.pathname.replace(/^\/api(\/v1)?/, ""),
    query: Object.fromEntries(url.searchParams),
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("articlesApi", () => {
  it("creates an article for a Client", async () => {
    answer(201, ARTICLE);
    await expect(articlesApi.create({ client_id: "cl", title: "Spring", html: "<p>Hi</p>" })).resolves.toEqual(ARTICLE);
    expect(sent()).toEqual({
      method: "POST",
      path: "/articles",
      query: {},
      body: { client_id: "cl", title: "Spring", html: "<p>Hi</p>" },
    });
  });

  it("publishes with a POST without a body", async () => {
    answer(200, { ...ARTICLE, status: "published" });
    await expect(articlesApi.publish("a1")).resolves.toMatchObject({ status: "published" });
    expect(sent()).toEqual({ method: "POST", path: "/articles/a1/publish", query: {}, body: undefined });
  });

  it("schedules with a PUT that carries exactly the given time", async () => {
    answer(200, ARTICLE);
    await articlesApi.schedule("a1", "2027-01-05T09:00:00.000Z");
    expect(sent()).toEqual({
      method: "PUT",
      path: "/articles/a1/schedule",
      query: {},
      body: { scheduled_at: "2027-01-05T09:00:00.000Z" },
    });
  });

  it("takes the time away with a DELETE on the schedule, not on the article", async () => {
    answer(200, ARTICLE);
    await expect(articlesApi.unschedule("a1")).resolves.toEqual(ARTICLE);
    expect(sent()).toEqual({ method: "DELETE", path: "/articles/a1/schedule", query: {}, body: undefined });
  });

  it("deletes an article and reads the empty 204 answer", async () => {
    answer(204);
    await expect(articlesApi.delete("a1")).resolves.toBeUndefined();
    expect(sent()).toEqual({ method: "DELETE", path: "/articles/a1", query: {}, body: undefined });
  });

  it("asks for a range with from and to", async () => {
    answer(200, { items: [], total: 0 });
    await articlesApi.list("cl", undefined, 2, 100, undefined, {
      from: "2027-01-01T05:00:00.000Z",
      to: "2027-02-01T05:00:00.000Z",
    });
    expect(sent()).toEqual({
      method: "GET",
      path: "/articles",
      query: {
        client_id: "cl",
        page: "2",
        page_size: "100",
        from: "2027-01-01T05:00:00.000Z",
        to: "2027-02-01T05:00:00.000Z",
      },
      body: undefined,
    });
  });

  it("sends no from and to without a range", async () => {
    answer(200, { items: [], total: 0 });
    await articlesApi.list("cl", "hidden", 1, 20, " spring ");
    expect(sent().query).toEqual({ client_id: "cl", status: "hidden", page: "1", page_size: "20", q: "spring" });
  });

  it("passes on the server's reason and code when it refuses", async () => {
    answer(409, { error: { code: "CAMPAIGN_NEEDS_REVIEW", message: "Approve its Campaign first.", detail: {} } });
    const err = await articlesApi.publish("a1").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(APIError);
    expect(err).toMatchObject({ status: 409, code: "CAMPAIGN_NEEDS_REVIEW", message: "Approve its Campaign first." });
  });
});

describe("the Campaign's schedule", () => {
  it("says so when the Blog does not go along, and sends nothing extra when it does", async () => {
    answer(200, { job_id: "j1", scheduled_at: "2027-01-05T09:00:00" });
    await campaignsApi.schedule("c1", "2027-01-05T09:00:00.000Z", ["x"], { withBlog: false });
    expect(sent().body).toEqual({ scheduled_at: "2027-01-05T09:00:00.000Z", platforms: ["x"], with_blog: false });

    fetchMock.mockReset();
    answer(200, { job_id: "j1" });
    await campaignsApi.publishNow("c1", ["x"], { withBlog: false });
    expect(sent().body).toEqual({ platforms: ["x"], with_blog: false });

    fetchMock.mockReset();
    answer(200, { job_id: "j1" });
    await campaignsApi.publishNow("c1", ["x"], { withBlog: true });
    expect(sent().body).toEqual({ platforms: ["x"] });

    fetchMock.mockReset();
    answer(200, { job_id: "j1" });
    await campaignsApi.publishNow("c1");
    expect(sent().body).toBeUndefined();
  });

  it("sends several times, as a new schedule or in place of what waits", async () => {
    const runs = [{ scheduled_at: "2027-01-05T09:00:00.000Z", platforms: ["x"] }];
    answer(200, { job_id: "j1", scheduled_at: "2027-01-05T09:00:00", runs: [] });
    await campaignsApi.scheduleRuns("c1", runs, { withBlog: false });
    expect(sent()).toEqual({
      method: "POST",
      path: "/campaigns/c1/publish/schedule",
      query: {},
      body: { runs, with_blog: false },
    });

    fetchMock.mockReset();
    answer(200, { job_id: "j1", scheduled_at: "2027-01-05T09:00:00", runs: [] });
    await campaignsApi.scheduleRuns("c1", runs, { withBlog: true, replace: true });
    expect(sent()).toMatchObject({ method: "PUT", body: { runs, with_blog: true } });
  });

  it("moves it with a PUT that carries exactly the given time", async () => {
    answer(200, { job_id: null, scheduled_at: "2027-01-05T09:00:00" });
    await expect(campaignsApi.reschedule("c1", "2027-01-05T09:00:00.000Z")).resolves.toMatchObject({ job_id: null });
    expect(sent()).toEqual({
      method: "PUT",
      path: "/campaigns/c1/publish/schedule",
      query: {},
      body: { scheduled_at: "2027-01-05T09:00:00.000Z" },
    });
  });
});
