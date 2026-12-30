// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { publishingApi } from "@/lib/api";

// The other half: test_the_answer_over_http in backend/tests/mcp/test_youtube_changes_nothing.py.
const URL_ = "http://localhost:8000/api/v1/clients/c1/connections/youtube";
const fetchMock = vi.fn<typeof fetch>();

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

it("saves the made for kids answer for the channel that was asked about", async () => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async () => Response.json({ made_for_kids: false }));
  expect(await publishingApi.saveYouTubeMadeForKids("c1", false, "UC1")).toEqual({ made_for_kids: false });
  await publishingApi.saveYouTubeMadeForKids("c1", true);
  const sent = fetchMock.mock.calls.map(([url, init]) => [init?.method, String(url), JSON.parse(String(init?.body))]);
  expect(sent).toEqual([
    ["PATCH", `${URL_}/settings`, { made_for_kids: false, channel_id: "UC1" }],
    ["PATCH", `${URL_}/settings`, { made_for_kids: true, channel_id: null }],
  ]);
});
