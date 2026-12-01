/** Story 31.9: export API paths, methods and exact bodies (the backend forbids extra keys). */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fetchAPI } from "@/lib/api";
import { clipExportApi } from "@/lib/clipping/export/exportApi";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

const mocked = vi.mocked(fetchAPI);
const base = "/clients/c%201/recordings/r1/clips/k1/export";

function last() {
  const [path, init] = mocked.mock.calls[mocked.mock.calls.length - 1] as [string, RequestInit | undefined];
  return { path, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined };
}

describe("clipExportApi", () => {
  beforeEach(() => mocked.mockClear());

  it("builds every route with the exact body", async () => {
    await clipExportApi.get("c 1", "r1", "k1");
    expect(last()).toEqual({ path: base, method: "GET", body: undefined });

    const start = { target: "local" as const, quality: "720p" as const, byte_size: 9 };
    await clipExportApi.start("c 1", "r1", "k1", start);
    expect(last()).toEqual({ path: base, method: "POST", body: start });

    await clipExportApi.confirm("c 1", "r1", "k1", "e1");
    expect(last()).toEqual({ path: `${base}/confirm`, method: "POST", body: { export_id: "e1" } });

    await clipExportApi.fail("c 1", "r1", "k1", "e1", "upload_failed", "x".repeat(3000));
    const fail = last();
    expect(fail.path).toBe(`${base}/fail`);
    expect(Object.keys(fail.body)).toEqual(["export_id", "code", "reason"]);
    expect(fail.body.reason).toHaveLength(2000);

    await clipExportApi.cancel("c 1", "r1", "k1", "e1");
    expect(last()).toEqual({ path: `${base}/cancel`, method: "POST", body: { export_id: "e1" } });
  });
});
