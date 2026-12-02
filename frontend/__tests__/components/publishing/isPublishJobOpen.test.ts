import { describe, expect, it } from "vitest";
import { isPublishJobOpen } from "@/lib/publishJob";

describe("isPublishJobOpen", () => {
  it("is open while a job runs", () => {
    expect(isPublishJobOpen({ status: "in_progress", error_details: null })).toBe(true);
    expect(isPublishJobOpen({ status: "pending", error_details: null })).toBe(true);
  });

  it("is open when the newest job only found another run holding the posts", () => {
    expect(isPublishJobOpen({ status: "failed", error_details: '{"x":"already_publishing"}' })).toBe(true);
  });

  it("is closed otherwise", () => {
    expect(isPublishJobOpen(null)).toBe(false);
    expect(isPublishJobOpen({ status: "complete", error_details: '{"x":"success"}' })).toBe(false);
    expect(isPublishJobOpen({ status: "failed", error_details: '{"x":"interrupted"}' })).toBe(false);
    expect(isPublishJobOpen({ status: "failed", error_details: '{"x":"already_publishing","li":"boom"}' })).toBe(false);
    expect(isPublishJobOpen({ status: "failed", error_details: "not json" })).toBe(false);
    expect(isPublishJobOpen({ status: "failed", error_details: "{}" })).toBe(false);
  });
});
