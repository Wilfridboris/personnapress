/** The notice shown as soon as the check finds that this computer cannot export clips. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ClipExportNotice } from "@/components/clipping/ClipExportNotice";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { LocalExportUnavailableSupport } from "@/lib/clipping/export/target";

const FULL: ClippingCapabilities = {
  webCodecs: true,
  worker: true,
  offscreenCanvas: true,
  mobile: false,
  videoDecode: true,
  audioDecode: true,
  videoEncode: {
    "1080p": { supported: true, hardware: true },
    "720p": { supported: true, hardware: true },
  },
  audioEncode: true,
  hardwareEncoder: true,
};

const BANNED = /[—–]|--|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]|please|successfully/iu;

const REASONS = [
  [
    "no_video_encode",
    { videoEncode: { "1080p": { supported: false, hardware: false }, "720p": { supported: false, hardware: false } } },
    "This computer cannot create H.264 video in the browser.",
  ],
  ["no_audio_encode", { audioEncode: false }, "This computer cannot create AAC audio in the browser."],
  ["no_offscreen_canvas", { offscreenCanvas: false }, "This browser cannot draw video frames in the background."],
] as const;

function supportFor(overrides: Partial<ClippingCapabilities>): LocalExportUnavailableSupport {
  const support = decideClippingSupport({ ...FULL, ...overrides });
  if (support.status !== "local_export_unavailable") throw new Error(`unexpected ${support.status}`);
  return support;
}

describe("ClipExportNotice", () => {
  it.each(REASONS)("explains %s without promising the cloud when cloud is off", (reason, overrides, cause) => {
    const support = supportFor(overrides);
    expect(support.reason).toBe(reason);
    render(<ClipExportNotice support={support} cloud={{ available: false, reason: "Cloud export is not available yet." }} />);
    const region = screen.getByRole("region", { name: "You can edit clips here, but not export them" });
    expect(screen.getByRole("heading", { name: "You can edit clips here, but not export them" })).toBeInTheDocument();
    const remedy =
      reason === "no_offscreen_canvas"
        ? "To export, open this recording in a current desktop version of Chrome or Edge and choose the same video file."
        : "To export, open this recording in a current desktop version of Chrome or Edge on a computer that can create H.264 video and AAC audio, and choose the same video file.";
    expect(region).toHaveTextContent(
      `${cause} Your transcript, clips, trims, crops and captions are saved as you work. ${remedy}`,
    );
    expect(region.textContent ?? "").not.toMatch(/cloud/i);
    expect(region.textContent ?? "").not.toMatch(BANNED);
  });

  it.each(REASONS)("says clips will be exported in the cloud for %s when cloud is on", (_reason, overrides, cause) => {
    render(<ClipExportNotice support={supportFor(overrides)} cloud={{ available: true, reason: null }} />);
    const region = screen.getByRole("region", { name: "Clips will be exported in the cloud" });
    expect(region).toHaveTextContent(`${cause} Clips will be exported in the cloud.`);
    expect(region.textContent ?? "").not.toMatch(BANNED);
  });

  it("uses the real cloud seam by default (cloud export is not available yet)", () => {
    render(<ClipExportNotice support={supportFor({ audioEncode: false })} />);
    expect(screen.getByRole("heading", { name: "You can edit clips here, but not export them" })).toBeInTheDocument();
  });
});
