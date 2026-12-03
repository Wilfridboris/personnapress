import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ClippingCapabilityGate } from "@/components/clipping/ClippingCapabilityGate";
import { ClippingCapabilityMessage } from "@/components/clipping/ClippingCapabilityMessage";
import {
  decideClippingSupport,
  type ClippingCapabilities,
  type ClippingSupport,
} from "@/lib/clipping/capabilities";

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

const BANNED = /[â€”â€“]|--|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;

function editor() {
  return <div data-testid="editor">Editor</div>;
}

describe("ClippingCapabilityGate", () => {
  it("shows a polite status line while checking", () => {
    render(
      <ClippingCapabilityGate detect={() => new Promise<ClippingSupport>(() => {})}>
        {editor}
      </ClippingCapabilityGate>,
    );
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("Checking this browser for video editing support.");
    expect(screen.queryByTestId("editor")).not.toBeInTheDocument();
  });

  it("renders the editor with the decision when supported", async () => {
    const children = vi.fn(editor);
    render(
      <ClippingCapabilityGate detect={async () => decideClippingSupport(FULL)}>
        {children}
      </ClippingCapabilityGate>,
    );
    expect(await screen.findByTestId("editor")).toBeInTheDocument();
    expect(children).toHaveBeenLastCalledWith(
      expect.objectContaining({ status: "full", preferredExport: "local" }),
    );
  });

  it("renders the editor under the export notice when this computer cannot export", async () => {
    render(
      <ClippingCapabilityGate
        detect={async () => decideClippingSupport({ ...FULL, audioEncode: false })}
        cloud={{ available: false, reason: "Cloud export is not available yet." }}
      >
        {editor}
      </ClippingCapabilityGate>,
    );
    const editorEl = await screen.findByTestId("editor");
    const notice = screen.getByRole("region", { name: "You can edit clips here, but not export them" });
    expect(notice).toHaveTextContent("This computer cannot create AAC audio in the browser.");
    expect(notice.textContent ?? "").not.toMatch(/cloud/i);
    expect(notice.compareDocumentPosition(editorEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Check finished: you can edit clips here, but not export them. The reason is below.",
    );
  });

  it("says clips will be exported in the cloud once cloud export is available", async () => {
    render(
      <ClippingCapabilityGate
        detect={async () => decideClippingSupport({ ...FULL, offscreenCanvas: false })}
        cloud={{ available: true, reason: null }}
      >
        {editor}
      </ClippingCapabilityGate>,
    );
    await screen.findByTestId("editor");
    expect(screen.getByRole("region", { name: "Clips will be exported in the cloud" })).toHaveTextContent(
      "This browser cannot draw video frames in the background. Clips will be exported in the cloud.",
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Check finished: clips will be exported in the cloud. The reason is below.",
    );
  });

  it("shows no export notice when export is fully supported", async () => {
    render(
      <ClippingCapabilityGate detect={async () => decideClippingSupport(FULL)}>{editor}</ClippingCapabilityGate>,
    );
    await screen.findByTestId("editor");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("");
  });

  it("names what is needed and never renders the editor when unsupported", async () => {
    render(
      <ClippingCapabilityGate detect={async () => decideClippingSupport({ ...FULL, webCodecs: false })}>
        {editor}
      </ClippingCapabilityGate>,
    );
    const alert = await screen.findByRole("region");
    expect(alert).toHaveTextContent("This browser cannot edit video");
    expect(alert).toHaveTextContent("a current desktop version of Chrome or Edge");
    expect(alert.textContent ?? "").not.toMatch(BANNED);
    expect(screen.getByRole("heading", { level: 2 })).toBeInTheDocument();
    expect(screen.queryByTestId("editor")).not.toBeInTheDocument();
  });

  it("explains the desktop requirement on a phone", async () => {
    render(
      <ClippingCapabilityGate detect={async () => decideClippingSupport({ ...FULL, mobile: true })}>
        {editor}
      </ClippingCapabilityGate>,
    );
    expect(await screen.findByRole("heading", { name: "The clip editor needs a computer" })).toBeInTheDocument();
  });

  it("treats a failed check as unsupported", async () => {
    render(
      <ClippingCapabilityGate detect={() => Promise.reject(new Error("boom"))}>
        {editor}
      </ClippingCapabilityGate>,
    );
    expect(await screen.findByRole("region")).toHaveTextContent("could not be checked");
    expect(screen.queryByTestId("editor")).not.toBeInTheDocument();
  });

  it("Check again re-runs detection with a 44px target", async () => {
    const detect = vi
      .fn<() => Promise<ClippingSupport>>()
      .mockResolvedValueOnce(decideClippingSupport({ ...FULL, videoDecode: false }))
      .mockResolvedValueOnce(decideClippingSupport(FULL));
    render(<ClippingCapabilityGate detect={detect}>{editor}</ClippingCapabilityGate>);
    const button = await screen.findByRole("button", { name: "Check again" });
    expect(button.className).toContain("min-h-11");
    await userEvent.click(button);
    expect(await screen.findByTestId("editor")).toBeInTheDocument();
    expect(detect).toHaveBeenCalledTimes(2);
  });

  it("moves focus to the heading when Check again still fails", async () => {
    const unsupported = decideClippingSupport({ ...FULL, videoDecode: false });
    const detect = vi.fn(async () => unsupported);
    render(<ClippingCapabilityGate detect={detect}>{editor}</ClippingCapabilityGate>);
    await userEvent.click(await screen.findByRole("button", { name: "Check again" }));
    const heading = await screen.findByRole("heading", { level: 2 });
    expect(heading).toHaveFocus();
  });

  it("does not re-run detection when the parent passes a new detect function", async () => {
    const calls = { n: 0 };
    const make = () => async () => {
      calls.n += 1;
      return decideClippingSupport(FULL);
    };
    const { rerender } = render(<ClippingCapabilityGate detect={make()}>{editor}</ClippingCapabilityGate>);
    await screen.findByTestId("editor");
    rerender(<ClippingCapabilityGate detect={make()}>{editor}</ClippingCapabilityGate>);
    rerender(<ClippingCapabilityGate detect={make()}>{editor}</ClippingCapabilityGate>);
    expect(calls.n).toBe(1);
  });

  it("gives each message its own heading id", () => {
    const support = decideClippingSupport({ ...FULL, webCodecs: false });
    if (support.status !== "unsupported") throw new Error("expected unsupported");
    render(
      <>
        <ClippingCapabilityMessage support={support} />
        <ClippingCapabilityMessage support={support} />
      </>,
    );
    const ids = screen.getAllByRole("heading", { level: 2 }).map((h) => h.id);
    expect(new Set(ids).size).toBe(2);
    expect(screen.getAllByRole("region")).toHaveLength(2);
  });
});

describe("ClippingCapabilityGate live region (Story 31.12)", () => {
  it("announces the unsupported result in the same live region that held the checking line", async () => {
    let finish: (s: ClippingSupport) => void = () => {};
    const support = decideClippingSupport({ ...FULL, mobile: true });
    render(
      <ClippingCapabilityGate
        detect={() => new Promise<ClippingSupport>((r) => (finish = r))}
        renderUnsupported={() => <p>Read-only details</p>}
      >
        {editor}
      </ClippingCapabilityGate>,
    );
    const live = screen.getByRole("status");
    expect(live.textContent).toMatch(/Checking this browser/);
    finish(support);
    expect(await screen.findByText("Read-only details")).toBeTruthy();
    // Same element, new text: a mounted live region announces the change.
    expect(screen.getAllByRole("status")).toContain(live);
    expect(live.textContent).toMatch(/not available here/);
    expect(live.className).toContain("sr-only");
    expect(screen.queryByTestId("editor")).toBeNull();
  });

  it("does not render the unsupported extra when editing is possible", async () => {
    render(
      <ClippingCapabilityGate detect={async () => decideClippingSupport(FULL)} renderUnsupported={() => <p>Read-only details</p>}>
        {editor}
      </ClippingCapabilityGate>,
    );
    expect(await screen.findByTestId("editor")).toBeTruthy();
    expect(screen.queryByText("Read-only details")).toBeNull();
  });
});
