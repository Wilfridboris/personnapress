/** Story 31.9: export target availability, default choice and the remembered preference. */
import { describe, expect, it } from "vitest";
import { checkFailedSupport, decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import {
  CLOUD_UNAVAILABLE_REASON,
  EXPORT_PREFERENCE_KEY,
  SLOW_LOCAL_NOTE,
  cloudExportAvailability,
  defaultExportChoice,
  initialExportChoice,
  localExportUnavailableCopy,
  localQualities,
  readExportPreference,
  targetAvailability,
  writeExportPreference,
} from "@/lib/clipping/export/target";

function caps(over: Partial<ClippingCapabilities> = {}, hw1080 = true, hw720 = true): ClippingCapabilities {
  return {
    webCodecs: true,
    worker: true,
    offscreenCanvas: true,
    mobile: false,
    videoDecode: true,
    audioDecode: true,
    videoEncode: { "1080p": { supported: true, hardware: hw1080 }, "720p": { supported: true, hardware: hw720 } },
    audioEncode: true,
    hardwareEncoder: hw1080 || hw720,
    ...over,
  };
}

function memoryStorage(initial: Record<string, string> = {}) {
  const data = { ...initial };
  return { getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => void (data[k] = v), data };
}

describe("export targets", () => {
  it("reports cloud unavailable with a plain reason from one function", () => {
    expect(cloudExportAvailability()).toEqual({ available: false, reason: CLOUD_UNAVAILABLE_REASON });
    expect(targetAvailability("cloud", decideClippingSupport(caps()))).toEqual(cloudExportAvailability());
  });

  it("defaults to Local at the hardware quality", () => {
    expect(defaultExportChoice(decideClippingSupport(caps()))).toEqual({ target: "local", quality: "1080p", note: null });
    expect(defaultExportChoice(decideClippingSupport(caps({}, false, true)))).toEqual({ target: "local", quality: "720p", note: null });
  });

  it("falls back to Local with a note and 720p when Cloud would be preferred but is unavailable", () => {
    const choice = defaultExportChoice(decideClippingSupport(caps({}, false, false)));
    expect(choice).toEqual({ target: "local", quality: "720p", note: SLOW_LOCAL_NOTE });
  });

  it("uses Cloud when preferred and available", () => {
    const choice = defaultExportChoice(decideClippingSupport(caps({}, false, false)), { available: true, reason: null });
    expect(choice.target).toBe("cloud");
  });

  it("has no target when local export is impossible and cloud is unavailable", () => {
    const support = decideClippingSupport(caps({ audioEncode: false }));
    const choice = defaultExportChoice(support);
    expect(choice.target).toBeNull();
    expect(choice.note).toBe(
      "This computer cannot create AAC audio in the browser. Export this clip from a current desktop version of Chrome or Edge on another computer.",
    );
    expect(choice.note).not.toMatch(/cloud/i);
    expect(targetAvailability("local", support).available).toBe(false);
    expect(defaultExportChoice(checkFailedSupport()).target).toBeNull();
  });

  it("preselects Cloud with the cause and the cloud line when cloud becomes available", () => {
    const support = decideClippingSupport(caps({ audioEncode: false }));
    const choice = defaultExportChoice(support, { available: true, reason: null });
    expect(choice).toEqual({
      target: "cloud",
      quality: "1080p",
      note: "This computer cannot create AAC audio in the browser. Clips will be exported in the cloud.",
    });
  });

  it("words the no-local-export copy from the cloud seam", () => {
    const support = decideClippingSupport(caps({ offscreenCanvas: false }));
    if (support.status !== "local_export_unavailable") throw new Error("expected local_export_unavailable");
    const off = localExportUnavailableCopy(support);
    expect(off.title).toBe("You can edit clips here, but not export them");
    // A browser limit: the remedy is another browser on this computer.
    expect(off.body).toBe(
      "This browser cannot draw video frames in the background. Your transcript, clips, trims, crops and captions are saved as you work. To export, open this recording in a current desktop version of Chrome or Edge and choose the same video file.",
    );
    expect(off.note).toBe(
      "This browser cannot draw video frames in the background. Export this clip from a current desktop version of Chrome or Edge.",
    );
    expect(defaultExportChoice(support).note).toBe(off.note);
    expect(`${off.title} ${off.body} ${off.note}`).not.toMatch(/cloud/i);
    const on = localExportUnavailableCopy(support, { available: true, reason: null });
    expect(on).toEqual({
      title: "Clips will be exported in the cloud",
      body: "This browser cannot draw video frames in the background. Clips will be exported in the cloud.",
      note: "This browser cannot draw video frames in the background. Clips will be exported in the cloud.",
    });
  });

  it("lists only encodable local qualities", () => {
    const support = decideClippingSupport(caps({ videoEncode: { "1080p": { supported: false, hardware: false }, "720p": { supported: true, hardware: true } } }));
    expect(localQualities(support)).toEqual(["720p"]);
    expect(localQualities(null)).toEqual(["1080p", "720p"]);
  });

  it("remembers the choice and ignores bad or unusable values", () => {
    const store = memoryStorage();
    writeExportPreference({ target: "local", quality: "720p" }, store);
    expect(readExportPreference(store)).toEqual({ target: "local", quality: "720p" });
    const support = decideClippingSupport(caps());
    expect(initialExportChoice(support, readExportPreference(store)).quality).toBe("720p");
    // A remembered cloud choice is ignored while cloud is unavailable.
    expect(initialExportChoice(support, { target: "cloud", quality: "1080p" }).target).toBe("local");
    expect(readExportPreference(memoryStorage({ [EXPORT_PREFERENCE_KEY]: "{bad" }))).toBeNull();
    expect(readExportPreference(memoryStorage({ [EXPORT_PREFERENCE_KEY]: '{"target":"x","quality":"1080p"}' }))).toBeNull();
  });

  it("survives storage that throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
    };
    expect(readExportPreference(broken)).toBeNull();
    expect(() => writeExportPreference({ target: "local", quality: "1080p" }, broken)).not.toThrow();
  });
});
