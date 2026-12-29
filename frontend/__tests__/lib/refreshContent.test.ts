import { describe, expect, it } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { failureText, isUnclearFailure } from "@/lib/failureText";
import { refreshContent } from "@/lib/refreshContent";
import { APIError } from "@/lib/api";

describe("refreshContent", () => {
  const LISTS = [
    ["campaigns", "cl", "list"],
    ["campaigns", "cl", "dashboard"],
    ["articles", "cl"],
    ["articles", "cl", "calendar", "2026-06"],
    ["calendar-campaigns", "cl", "2026-06"],
    ["calendar-review", "cl"],
  ];

  function stale(options?: Parameters<typeof refreshContent>[1]) {
    const qc = new QueryClient();
    const keys = [...LISTS, ["campaign", "c1"], ["article", "a1"], ["article", "a2"], ["clients"]];
    for (const key of keys) qc.setQueryData(key, {});
    refreshContent(qc, options);
    return keys.filter((key) => qc.getQueryState(key)?.isInvalidated).map((key) => key.join("/"));
  }

  it("reads every list again: Content, Dashboard, Blog, Calendar and Needs your attention", () => {
    expect(stale()).toEqual(LISTS.map((key) => key.join("/")));
  });

  it("also reads the named Campaign and article again, and no other", () => {
    expect(stale({ campaignId: "c1", articleId: "a1" })).toEqual([...LISTS.map((k) => k.join("/")), "campaign/c1", "article/a1"]);
    expect(stale({ campaignId: null, articleId: null })).toHaveLength(LISTS.length);
  });
});

describe("failureText", () => {
  it("passes on the reason of a refusal", () => {
    const refused = new APIError("Choose a time in the future.", "SCHEDULED_AT_IN_PAST", 400);
    expect(failureText(refused)).toBe("Choose a time in the future.");
    expect(isUnclearFailure(refused)).toBe(false);
  });

  it("hides server words when the server broke or the answer was lost", () => {
    const broke = new APIError("Internal Server Error", "UNKNOWN_ERROR", 500);
    expect(failureText(broke)).toBe("This did not work. Try again in a minute.");
    expect(isUnclearFailure(broke)).toBe(true);
    expect(isUnclearFailure(new APIError("Failed to fetch", "NETWORK_ERROR", 0))).toBe(true);
    expect(failureText(new TypeError("x"), "Not saved.")).toBe("Not saved.");
  });
});
