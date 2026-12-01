/** Story 31.7: the production worker operations load the face detector for analyze-reframe. */
import { describe, expect, it, vi } from "vitest";
import { fakeAdapter, fakeHandle } from "./fakes";

const detector = { id: "mocked@1", detect: vi.fn(() => [{ cx: 0.3, cy: 0.4, width: 0.2, height: 0.2, score: 0.9 }]), close: vi.fn() };
const load = vi.fn(async () => detector);
vi.mock("@/lib/clipping/reframe/mediapipeDetector", () => ({ loadMediapipeFaceDetector: load }));

describe("createWorkerOperations", () => {
  it("wires the lazily loaded detector into analyze-reframe", async () => {
    const OffscreenCanvasStub = class {
      getContext() {
        return {};
      }
    };
    vi.stubGlobal("OffscreenCanvas", OffscreenCanvasStub);
    const { createWorkerOperations } = await import("@/lib/clipping/worker/workerOperations");
    const scope = { fetch: vi.fn() as unknown as typeof fetch, location: { origin: "http://localhost:3000" } };
    const ops = createWorkerOperations(scope, fakeAdapter(fakeHandle()));
    expect(load).not.toHaveBeenCalled();
    const result = await ops["analyze-reframe"](
      { file: new Blob([]), timestamps: [0, 0.5, 1], aspect: "9:16" },
      { signal: new AbortController().signal, progress: () => {} },
    );
    expect(load).toHaveBeenCalledWith(scope, "http://localhost:3000");
    expect(result.crop.analysis).toEqual({ status: "faces", detector: "mocked@1" });
    expect(detector.close).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });
});
