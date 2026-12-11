import { describe, it, expect, vi, beforeEach } from "vitest";
import { useState, type ReactNode } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const replace = vi.fn();
let mockStep: string | null = null;
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  useSearchParams: () => ({ get: (k: string) => (k === "step" ? mockStep : null) }),
  usePathname: () => "/campaigns/new/media",
}));

const api = vi.hoisted(() => ({
  uploadImage: vi.fn(),
  startVideoUpload: vi.fn(),
  confirmVideo: vi.fn(),
  remove: vi.fn(),
  plan: vi.fn(),
  create: vi.fn(),
}));
vi.mock("@/lib/mediaStagingApi", () => ({ mediaStagingApi: api, CANCELLED_CODE: "UPLOAD_CANCELLED" }));

import PostMyMediaPage from "@/app/(app)/campaigns/new/media/page";
import { MediaFlow, type MediaStepTwoProps } from "@/components/media/MediaFlow";
import { MediaStepper } from "@/components/media/MediaStepper";
import { useClientStore } from "@/lib/stores/useClientStore";
import { writeStagedItems } from "@/lib/mediaStagingSession";
import type { ClientListItem } from "@/lib/types";

/** Step 2 (s30) reads the plan through React Query. */
function Wrapper({ children }: { children: ReactNode }) {
  const [qc] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const BANNED = /[—]|--|!|[\u{1F300}-\u{1FAFF}]/u;
const LATER = new Date(Date.now() + 23 * 3600_000).toISOString();

function stageOne() {
  writeStagedItems("c1", [
    { key: "a", kind: "image", name: "a.jpg", status: "ready", token: "img-a", uploadToken: null, stagedId: "sa", previewUrl: "https://cdn/a.jpg", expiresAt: LATER, durationSeconds: null, width: null, height: null },
  ]);
}

beforeEach(() => {
  sessionStorage.clear();
  replace.mockReset();
  mockStep = null;
  Object.values(api).forEach((fn) => fn.mockReset());
  api.remove.mockResolvedValue(undefined);
  api.plan.mockResolvedValue({ platforms: [], unconnected: [] });
  useClientStore.setState({
    clients: [{ id: "c1", name: "Acme" }] as ClientListItem[],
    activeClientId: "c1",
    isInitialized: true,
    loadFailed: false,
  });
});

describe("MediaStepper", () => {
  it("marks the current step for screen readers and the finished ones as done", () => {
    render(<MediaStepper current={2} />);
    const steps = within(screen.getByRole("navigation", { name: "Steps" })).getAllByRole("listitem");
    expect(steps.map((s) => s.textContent)).toEqual([
      "Step 1: Add media, done",
      "2Step 2: Choose where it goes",
      "3Step 3: Review",
    ]);
    expect(steps[1]).toHaveAttribute("aria-current", "step");
    expect(steps[0]).not.toHaveAttribute("aria-current");
  });
});

describe("Post my media page", () => {
  it("opens on step 1 with the drop zone and a disabled Continue", () => {
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByRole("heading", { level: 1, name: "Post my media" })).toBeInTheDocument();
    expect(screen.getByText("For Acme")).toBeInTheDocument();
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Add media");
    expect(screen.getByRole("button", { name: "Choose files" })).toBeInTheDocument();
    const input = screen.getByTestId("media-drop-input");
    expect(input).toHaveAttribute("accept", expect.stringContaining("video/quicktime"));
    expect(input).toHaveAttribute("accept", expect.stringContaining("image/webp"));
    const cont = screen.getByRole("button", { name: "Continue" });
    expect(cont).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("Add at least one image or video.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("asks for a Client first when there is none", () => {
    useClientStore.setState({ activeClientId: null, clients: [], isInitialized: true });
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByText("Create a Client first. Everything you make belongs to one.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
  });

  it("shows each dropped file with its progress, then enables Continue once one has uploaded", async () => {
    let resolve!: (v: unknown) => void;
    api.uploadImage.mockImplementation((_c: string, _f: File, opts: { onProgress: (a: number, b: number) => void }) => {
      opts.onProgress(30, 100);
      return new Promise((r) => (resolve = r));
    });
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    const zone = document.querySelector("[data-media-drop-zone]") as HTMLElement;
    fireEvent.drop(zone, {
      dataTransfer: { files: [new File(["x"], "photo.jpg", { type: "image/jpeg" }), new File(["x"], "notes.pdf", { type: "application/pdf" })] },
    });
    const list = screen.getByRole("list", { name: "Your media" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(within(list).getByText("30%")).toBeInTheDocument();
    expect(within(list).getByText("Add a JPEG, PNG or WebP image, or an MP4 or MOV video.")).toBeInTheDocument();
    expect(screen.getByText("Wait for a file to finish uploading.")).toBeInTheDocument();

    await act(async () =>
      resolve({ token: "img-1", kind: "image", url: "https://cdn/1.jpg", name: "photo.jpg", staged_id: "s1", expires_at: LATER }),
    );
    const cont = screen.getByRole("button", { name: "Continue" });
    expect(cont).not.toHaveAttribute("aria-disabled");
    expect(screen.getByText("1 image.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove notes.pdf" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);

    fireEvent.click(cont);
    expect(replace).toHaveBeenCalledWith("/campaigns/new/media?step=2", { scroll: false });
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Choose where it goes");
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Choose where it goes" }));
  });

  it("shows a video being checked as Processing, with Continue enabled", () => {
    writeStagedItems("c1", [
      { key: "v", kind: "video", name: "clip.mp4", status: "processing", token: null, uploadToken: "up-1", stagedId: "v1", previewUrl: null, expiresAt: LATER, durationSeconds: null, width: null, height: null },
    ]);
    api.confirmVideo.mockReturnValue(new Promise(() => undefined));
    render(<PostMyMediaPage />);
    const item = within(screen.getByRole("list", { name: "Your media" })).getByRole("listitem");
    expect(within(item).getByText("Processing")).toBeInTheDocument();
    expect(item.querySelector('[data-media-thumb="processing"]')).not.toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).not.toHaveAttribute("aria-disabled");
    expect(screen.getByText("1 video. Videos keep being checked while you go on.")).toBeInTheDocument();
  });

  it("returns to step 2 with the files kept after a reload or the OAuth trip", () => {
    stageOne();
    mockStep = "2";
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Choose where it goes");
  });

  it("falls back to step 1 when step 2 is asked for with nothing staged", () => {
    mockStep = "2";
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Add media");
  });

  it("says which files expired", () => {
    writeStagedItems("c1", [
      { key: "b", kind: "video", name: "old.mp4", status: "ready", token: "vid-b", uploadToken: null, stagedId: "sb", previewUrl: null, expiresAt: "2020-01-01T00:00:00Z", durationSeconds: 5, width: 1, height: 1 },
    ]);
    render(<PostMyMediaPage />, { wrapper: Wrapper });
    expect(screen.getByText("old.mp4: This file expired. Add it again.")).toBeInTheDocument();
    expect(api.remove).toHaveBeenCalledWith("c1", "vid-b");
  });

  it("gives step 2 the batch, Back and the heading focus target", () => {
    stageOne();
    const seen: Omit<MediaStepTwoProps, "headingRef" | "onBack">[] = [];
    function StepTwo({ headingRef, onBack, ...rest }: MediaStepTwoProps) {
      seen.push(rest);
      return (
        <section>
          <h2 ref={headingRef} tabIndex={-1}>
            Choose where it goes
          </h2>
          <button type="button" onClick={onBack}>
            Back
          </button>
        </section>
      );
    }
    render(<MediaFlow clientId="c1" initialStep={2} StepTwo={StepTwo} />);
    expect(seen.at(-1)?.staging.readyTokens).toEqual(["img-a"]);
    expect(seen.at(-1)?.staging.readyCount).toBe(1);
    expect(seen.at(-1)?.clientId).toBe("c1");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(replace).toHaveBeenCalledWith("/campaigns/new/media", { scroll: false });
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Add media");
    expect(screen.getByRole("list", { name: "Your media" })).toBeInTheDocument();
  });
});
