/** Story 31.7: the MediaPipe adapter maps boxes to fractions and loads only from this origin. */
import { describe, expect, it, vi } from "vitest";

const forVisionTasks = vi.fn(async (base: string, module: boolean) => ({ base, module }));
const close = vi.fn();
const detect = vi.fn(() => ({
  detections: [
    { categories: [{ score: 0.9 }], boundingBox: { originX: 100, originY: 50, width: 64, height: 64 } },
    { categories: [], boundingBox: undefined },
  ],
}));
const createFromOptions = vi.fn(async () => ({ detect, close }));

vi.mock("@mediapipe/tasks-vision", () => ({
  FilesetResolver: { forVisionTasks },
  FaceDetector: { createFromOptions },
}));

describe("loadMediapipeFaceDetector", () => {
  it("loads from this origin and converts pixel boxes to fractions of the canvas", async () => {
    const { loadMediapipeFaceDetector } = await import("@/lib/clipping/reframe/mediapipeDetector");
    const scope = { fetch: vi.fn() as unknown as typeof fetch, importScripts: () => {} };
    const d = await loadMediapipeFaceDetector(scope, "http://localhost:3000");
    expect(forVisionTasks).toHaveBeenCalledWith("http://localhost:3000/vendor/mediapipe/tasks-vision-1.2.3", false);
    expect(createFromOptions).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        baseOptions: {
          modelAssetPath: "http://localhost:3000/vendor/mediapipe/models/blaze_face_short_range.tflite",
          delegate: "CPU",
        },
        runningMode: "IMAGE",
      }),
    );
    const faces = await d.detect({} as OffscreenCanvas, 320, 180);
    expect(faces).toHaveLength(1);
    expect(faces[0].cx).toBeCloseTo(132 / 320, 12);
    expect(faces[0].cy).toBeCloseTo(82 / 180, 12);
    expect(faces[0].width).toBeCloseTo(64 / 320, 12);
    expect(faces[0].height).toBeCloseTo(64 / 180, 12);
    expect(faces[0].score).toBe(0.9);
    d.close();
    expect(close).toHaveBeenCalled();
    // The guard was installed before loading.
    await expect(scope.fetch(["https:", "", "elsewhere.test"].join("/"))).rejects.toThrow(TypeError);
  });
});
