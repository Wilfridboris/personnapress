import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  COVER_FRAME_FAILED,
  COVER_MAX_BYTES,
  COVER_NO_ROOM,
  COVER_UNREADABLE,
  COVER_WRONG_TYPE,
  TRIAL_AUDIENCE,
  TRIAL_CHOICES,
  TRIAL_PLANNED,
  TRIAL_POSTED,
  applyToAllHint,
  coverLeftOut,
  coverSource,
  formatMoment,
  frameToCover,
  imageToCover,
  lastMoment,
  lostCover,
  momentStep,
  otherVideoPosts,
  publicAlt,
  shapeWarning,
  switchLoses,
  TRIAL_HINT,
  TRIAL_WHO_CAN,
} from "@/lib/videoCover";
import type { CampaignPostFormatState } from "@/lib/types";

function leg(
  platform: string,
  post_format: CampaignPostFormatState["post_format"],
  extra: Partial<CampaignPostFormatState> = {},
): CampaignPostFormatState {
  return {
    platform,
    post_format,
    available_formats: [post_format],
    locked: false,
    status: "pending",
    media_refs: ["v1"],
    takes_cover: ["instagram:reel", "x:video", "linkedin:video"].includes(`${platform}:${post_format}`),
    ...extra,
  };
}

describe("moments of a video", () => {
  it("writes a moment to a tenth of a second", () => {
    expect(formatMoment(0)).toBe("0:00.0");
    expect(formatMoment(4200)).toBe("0:04.2");
    expect(formatMoment(61_900)).toBe("1:01.9");
    expect(formatMoment(3_661_000)).toBe("1:01:01.0");
  });

  it("ends before the video does, as the server asks", () => {
    expect(lastMoment(24)).toBe(23_900);
    expect(lastMoment(24.05)).toBe(24_000);
    expect(lastMoment(0.05)).toBe(0);
    expect(lastMoment(0)).toBe(0);
    expect(lastMoment(NaN)).toBe(0);
    for (const seconds of [1, 9.97, 12.345, 60.1]) expect(lastMoment(seconds)).toBeLessThan(seconds * 1000);
  });
});

describe("the steps of the frame choice", () => {
  it("grow with the video, so a thumb can reach every part of it", () => {
    expect([10, 60, 61, 300, 600, 7200].map(momentStep)).toEqual([100, 100, 500, 500, 1000, 5000]);
  });
});

describe("the words of a cover", () => {
  it("names the video of a frame that came from another one", () => {
    expect(coverSource({ cover_media_id: "i" }, "Frame at 1:04.2 of pruning an apple tree.mp4")).toBe("Frame of pruning an apple tree.mp4");
    expect(coverSource({ cover_media_id: "i" }, "Cover for a.mp4")).toBe("Your image");
    expect(coverSource({ cover_media_id: "i", cover_offset_ms: 100 }, "Frame at 0:00.1 of a.mp4")).toBe("Frame at 0:00.1");
  });

  it("never lets a working name or a file name become public alt text", () => {
    for (const name of ["Frame at 0:04.2 of a.mp4", "Cover for a.mp4", "IMG_2041.JPG", "holiday.webp", " ", null, undefined]) {
      expect(publicAlt(name)).toBe("");
    }
    expect(publicAlt(" A desk by a window. ")).toBe("A desk by a window.");
    expect(publicAlt("Cover of a magazine on a table")).toBe("Cover of a magazine on a table");
  });

  it("says what a format switch removes, only what applies", () => {
    expect(switchLoses(leg("instagram", "reel", { cover_media_id: "i", trial: "auto" }))).toBe(
      "Switching format removes the cover and the Trial Reel choice.",
    );
    expect(switchLoses(leg("instagram", "reel", { cover_offset_ms: 0 }))).toBe("Switching format removes the cover.");
    expect(switchLoses(leg("instagram", "reel", { trial: "manual" }))).toBe("Switching format removes the Trial Reel choice.");
    expect(switchLoses(leg("instagram", "reel"))).toBeNull();
    expect(switchLoses(undefined)).toBeNull();
  });

  it("knows when a save took the cover away", () => {
    const covered = leg("x", "video", { cover_media_id: "i" });
    expect(lostCover(covered, leg("x", "video"))).toBe(true);
    expect(lostCover(covered, covered)).toBe(false);
    expect(lostCover(leg("x", "video"), leg("x", "video"))).toBe(false);
    expect(lostCover(covered, undefined)).toBe(false);
  });

  it("warns about the shape of this post and of the others", () => {
    expect(shapeWarning("image", "instagram", false, [])).toBeNull();
    expect(shapeWarning("image", "instagram", true, ["X Video", "LinkedIn Video"])).toBe(
      "This image is not the same shape as the post. Instagram may cut it to what you see here. It may also be cut on X Video and LinkedIn Video.",
    );
  });

  it("names a frame by its moment, the first frame included, and an own image", () => {
    expect(coverSource({ cover_media_id: "i", cover_offset_ms: 4200 })).toBe("Frame at 0:04.2");
    expect(coverSource({ cover_media_id: "i", cover_offset_ms: 0 })).toBe("Frame at 0:00.0");
    expect(coverSource({ cover_media_id: "i", cover_offset_ms: null })).toBe("Your image");
    expect(coverSource({ cover_media_id: null, cover_offset_ms: null })).toBeNull();
    expect(coverSource({})).toBeNull();
  });

  it("uses no dashes as punctuation and claims nothing about a shared trial", () => {
    const words = [
      TRIAL_AUDIENCE, TRIAL_HINT, TRIAL_WHO_CAN, COVER_NO_ROOM, coverLeftOut("x"), COVER_WRONG_TYPE, COVER_UNREADABLE, COVER_FRAME_FAILED,
      ...TRIAL_CHOICES.flatMap((c) => [c.label, c.hint]), ...Object.values(TRIAL_PLANNED), ...Object.values(TRIAL_POSTED),
    ].join(" ");
    expect(words).not.toMatch(/\u2014|\u2013|--/);
    expect(Object.values(TRIAL_POSTED).join(" ")).not.toMatch(/was shared|has shared|is shared/i);
  });
});

describe("the other video posts", () => {
  const ids = new Set(["v1", "v2"]);

  it("splits them by whether their platform takes a cover", () => {
    const others = otherVideoPosts(
      [
        leg("instagram", "reel"),
        leg("x", "video"),
        leg("linkedin", "video", { media_refs: ["v2"] }),
        leg("facebook_page", "reel"),
        leg("threads", "video"),
      ],
      "instagram",
      ids,
    );
    expect(others.takes.map((s) => s.platform)).toEqual(["x", "linkedin"]);
    expect(applyToAllHint(others, "v1")).toBe(
      "Also goes on X Video and LinkedIn Video. LinkedIn Video shows a different video. Facebook Reel and Threads Video do not take a cover.",
    );
  });

  it("leaves out posts that cannot change, hold no video or are not in the Campaign", () => {
    const others = otherVideoPosts(
      [
        leg("instagram", "story"),
        leg("linkedin", "video", { status: "published", locked: true }),
        leg("x", "video", { publish_activity: { phase: "processing", in_flight: true } as never }),
        leg("facebook_page", "feed", { media_refs: [] }),
        leg("threads", "video", { included: false }),
      ],
      "none",
      ids,
    );
    expect(others.takes).toEqual([]);
    expect(others.without).toEqual(["Instagram Story"]);
    expect(otherVideoPosts([leg("x", "video", { media_refs: [] })], "instagram", ids)).toEqual({
      takes: [],
      empty: ["X Video"],
      without: [],
    });
    // A Story of images is not a video post.
    expect(otherVideoPosts([leg("instagram", "story", { media_refs: ["m1"] })], "x", ids).without).toEqual([]);
  });

  it("says does for one platform and nothing when all take it", () => {
    expect(applyToAllHint({ takes: [leg("x", "video")], empty: [], without: ["Threads Video"] }, "v1")).toBe(
      "Also goes on X Video. Threads Video does not take a cover.",
    );
    expect(applyToAllHint({ takes: [leg("x", "video")], empty: [], without: [] }, "v1")).toBe("Also goes on X Video.");
  });

  it("names every cover it replaces, but not the same cover again", () => {
    const takes = [leg("x", "video", { cover_media_id: "c1" }), leg("linkedin", "video", { cover_media_id: "c2" })];
    expect(applyToAllHint({ takes, empty: [], without: [] }, "v1")).toBe(
      "Also goes on X Video and LinkedIn Video. This replaces the covers X Video and LinkedIn Video have now.",
    );
    expect(applyToAllHint({ takes, empty: [], without: [] }, "v1", "c1")).toBe(
      "Also goes on X Video and LinkedIn Video. This replaces the cover LinkedIn Video has now.",
    );
  });
});

describe("the JPEG", () => {
  const drawn: { width: number; height: number; quality?: number; type?: string }[] = [];
  let sizes: number[];
  let decode: () => Promise<void>;
  let canvases: HTMLCanvasElement[];
  const context = { fillStyle: "", fillRect: vi.fn(), drawImage: vi.fn() };

  beforeEach(() => {
    drawn.length = 0;
    canvases = [];
    vi.clearAllMocks();
    sizes = [1000];
    decode = async () => undefined;
    vi.stubGlobal(
      "Image",
      class {
        src = "";
        naturalWidth = 4000;
        naturalHeight = 2000;
        decode = () => decode();
      },
    );
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as never);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (this: HTMLCanvasElement, cb, type, quality) {
      if (!canvases.includes(this)) canvases.push(this);
      drawn.push({ width: this.width, height: this.height, type, quality });
      const size = sizes.length > 1 ? (sizes.shift() as number) : sizes[0];
      const blob = new Blob(["x"], { type: "image/jpeg" });
      Object.defineProperty(blob, "size", { value: size });
      cb(blob);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it.each([
    ["cover.png", "image/png"],
    ["cover.webp", "image/webp"],
    ["cover.jpg", "image/jpeg"],
    // Some systems give no type for a file.
    ["cover.WEBP", ""],
  ])("turns %s into a JPEG no longer than 1920 on a side", async (name, type) => {
    const blob = await imageToCover(new File(["x"], name, { type }));
    expect(blob.type).toBe("image/jpeg");
    expect(drawn).toEqual([{ width: 1920, height: 960, type: "image/jpeg", quality: 0.9 }]);
  });

  it("makes the image plainer, then smaller, until it is at most 5 MB", async () => {
    sizes = [COVER_MAX_BYTES + 1, COVER_MAX_BYTES + 1, COVER_MAX_BYTES];
    const blob = await imageToCover(new File(["x"], "big.png", { type: "image/png" }));
    expect(blob.size).toBeLessThanOrEqual(COVER_MAX_BYTES);
    expect(drawn.map((d) => d.width)).toEqual([1920, 1920, 1440]);
    // One canvas for every try, emptied after the last.
    expect(canvases).toHaveLength(1);
    expect([canvases[0].width, canvases[0].height]).toEqual([0, 0]);
  });

  it("draws the whole picture on white", async () => {
    await imageToCover(new File(["x"], "a.png", { type: "image/png" }));
    expect(context.fillStyle).toBe("#FFFFFF");
    expect(context.fillRect).toHaveBeenCalledWith(0, 0, 1920, 960);
    expect(context.drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, 1920, 960);
    expect(context.fillRect.mock.invocationCallOrder[0]).toBeLessThan(context.drawImage.mock.invocationCallOrder[0]);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:x");
  });

  it("allows 5 MB and no more, and has its own words for a picture or a device without room", async () => {
    const png = () => new File(["x"], "a.png", { type: "image/png" });
    expect(COVER_MAX_BYTES).toBe(5_242_880);
    sizes = [COVER_MAX_BYTES + 1];
    await expect(imageToCover(png())).rejects.toThrow(COVER_NO_ROOM);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:x");
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(null);
    await expect(imageToCover(png())).rejects.toThrow(COVER_NO_ROOM);
  });

  it("refuses another kind of file and an image it cannot read, in plain words", async () => {
    await expect(imageToCover(new File(["x"], "notes.pdf", { type: "application/pdf" }))).rejects.toThrow(COVER_WRONG_TYPE);
    decode = async () => {
      throw new Error("EncodingError");
    };
    await expect(imageToCover(new File(["x"], "broken.png", { type: "image/png" }))).rejects.toThrow(COVER_UNREADABLE);
  });

  function player(state: { seeking: boolean; readyState: number }) {
    const el = document.createElement("video");
    Object.defineProperties(el, {
      seeking: { get: () => state.seeking },
      readyState: { get: () => state.readyState },
      videoWidth: { value: 720 },
      videoHeight: { value: 1280 },
    });
    return el;
  }

  it("waits for the chosen frame before it draws it", async () => {
    const state = { seeking: true, readyState: 1 };
    const el = player(state);
    const cover = frameToCover(el);
    await Promise.resolve();
    expect(drawn).toHaveLength(0);
    state.seeking = false;
    state.readyState = 4;
    el.dispatchEvent(new Event("seeked"));
    expect((await cover).type).toBe("image/jpeg");
    expect(drawn[0]).toMatchObject({ width: 720, height: 1280 });
  });

  it("waits for the frame to be painted, and not longer than a moment", async () => {
    const el = player({ seeking: false, readyState: 4 });
    let paint: () => void = () => undefined;
    el.requestVideoFrameCallback = vi.fn((done) => {
      paint = done as never;
      return 1;
    });
    const cover = frameToCover(el);
    await new Promise((r) => setTimeout(r, 20));
    expect(drawn).toHaveLength(0);
    paint();
    await cover;
    expect(drawn).toHaveLength(1);

    vi.useFakeTimers();
    const late = frameToCover(el);
    await vi.advanceTimersByTimeAsync(299);
    expect(drawn).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await late;
    expect(drawn).toHaveLength(2);
  });

  it("gives up on a frame that never comes, or a video that fails", async () => {
    const el = player({ seeking: false, readyState: 1 });
    vi.useFakeTimers();
    const never = expect(frameToCover(el)).rejects.toThrow(COVER_FRAME_FAILED);
    await vi.advanceTimersByTimeAsync(10_000);
    await never;
    const broken = expect(frameToCover(el)).rejects.toThrow(COVER_FRAME_FAILED);
    el.dispatchEvent(new Event("error"));
    await broken;
    expect(context.drawImage).not.toHaveBeenCalled();
  });

  it("says plainly when the video gave no permission to read its frames", async () => {
    vi.mocked(HTMLCanvasElement.prototype.toBlob).mockImplementation(() => {
      throw new DOMException("tainted", "SecurityError");
    });
    await expect(frameToCover(player({ seeking: false, readyState: 4 }))).rejects.toThrow(COVER_FRAME_FAILED);
  });
});
