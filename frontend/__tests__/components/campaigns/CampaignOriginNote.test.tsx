/** Story 31.10: the "Made from a clip" note on the Campaign page, with fakes. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Job } from "@/lib/types";
import { campaignHref, clipsRecordingHref } from "@/lib/routes";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn() }) }));

let job: Partial<Job> | null = null;
vi.mock("@/hooks/useJobStatus", () => ({
  useJobStatus: (id: string | null) => ({ job: id ? job : null, isPolling: false, error: null }),
  isJobTerminal: (j: Partial<Job> | null) => !!j && ["complete", "completed", "failed"].includes(j.status as string),
}));

import { CampaignOriginNote } from "@/components/campaigns/CampaignOriginNote";

const ORIGIN = { type: "clip" as const, clip_id: "c1", recording_id: "r1", title: "Why pricing fails", copy_job_id: "j1" };

function campaign(over: Record<string, unknown> = {}) {
  return {
    id: "camp1",
    client_id: "cl1",
    status: "pending_approval",
    origin: ORIGIN,
    x_post: null,
    linkedin_post: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    ...over,
  } as never;
}

beforeEach(() => {
  job = null;
  refresh.mockReset();
});

describe("CampaignOriginNote", () => {
  it("renders nothing for a normal Campaign", () => {
    const { container } = render(<CampaignOriginNote campaign={campaign({ origin: null })} />);
    expect(container.innerHTML).toBe("");
  });

  it("says Made from a clip and hides the recording link when the route helper is turned off", () => {
    render(<CampaignOriginNote campaign={campaign()} recordingHref={(c, r) => clipsRecordingHref(c, r, false)} />);
    expect(screen.getByText("Made from a clip")).toBeTruthy();
    expect(screen.getByText("Why pricing fails")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("links back to the recording through the default route helper (Story 31.12)", () => {
    render(<CampaignOriginNote campaign={campaign()} />);
    expect(screen.getByRole("link", { name: "Open the recording" }).getAttribute("href")).toBe("/clients/cl1/clips/r1");
  });

  it("shows a status line while the text is drafted and refreshes once it is done", async () => {
    job = { id: "j1", status: "in_progress" };
    const { rerender } = render(<CampaignOriginNote campaign={campaign()} />);
    expect(screen.getByRole("status").textContent).toMatch(/Writing the post text/);
    job = { id: "j1", status: "complete" };
    rerender(<CampaignOriginNote campaign={campaign()} />);
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
  });

  it("offers a retry when the draft failed and the text is empty", async () => {
    job = { id: "j1", status: "failed" };
    const retry = vi.fn(async () => ({ job_id: "j2" }));
    render(<CampaignOriginNote campaign={campaign()} retry={retry} />);
    fireEvent.click(screen.getByRole("button", { name: "Write the post text" }));
    await waitFor(() => expect(retry).toHaveBeenCalledWith("camp1"));
    // The new job has not answered yet: the line says it is running, focus stays on it.
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/Writing the post text/));
    expect(document.activeElement).toBe(screen.getByRole("status"));
  });

  it("shows the retry error and no retry for a published Campaign", async () => {
    job = { id: "j1", status: "failed" };
    const retry = vi.fn(async () => {
      throw new Error("x");
    });
    const { unmount } = render(<CampaignOriginNote campaign={campaign()} retry={retry} />);
    fireEvent.click(screen.getByRole("button", { name: "Write the post text" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not be started/);
    unmount();
    render(<CampaignOriginNote campaign={campaign({ status: "published" })} />);
    expect(screen.queryByRole("button", { name: "Write the post text" })).toBeNull();
  });

  it("does not refresh when the job was already done at load", () => {
    job = { id: "j1", status: "complete" };
    render(<CampaignOriginNote campaign={campaign({ x_post: "done" })} />);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("offers a retry when no draft job exists and the text is empty", () => {
    render(<CampaignOriginNote campaign={campaign({ origin: { ...ORIGIN, copy_job_id: null } })} />);
    expect(screen.getByRole("button", { name: "Write the post text" })).toBeTruthy();
  });

  it("no retry once text exists", () => {
    job = { id: "j1", status: "failed" };
    render(<CampaignOriginNote campaign={campaign({ x_post: "Written by hand" })} />);
    expect(screen.queryByRole("button", { name: "Write the post text" })).toBeNull();
  });
});

describe("CampaignOriginNote for Post my media (batch 10)", () => {
  const MEDIA = { type: "media" as const, platforms: ["instagram", "linkedin"], item_count: 3, copy_job_id: "j1" };

  it("says From media with the file count and no recording link", () => {
    render(<CampaignOriginNote campaign={campaign({ origin: MEDIA })} />);
    expect(screen.getByText("From media")).toBeTruthy();
    expect(screen.getByText("3 files")).toBeTruthy();
    expect(screen.queryByText("Made from a clip")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("says the post text is being written while the copy job runs, then refreshes", async () => {
    job = { id: "j1", status: "pending" };
    const { rerender } = render(<CampaignOriginNote campaign={campaign({ origin: MEDIA })} />);
    expect(screen.getByRole("status").textContent).toBe("Writing the post text in the Client voice.");
    job = { id: "j1", status: "complete" };
    rerender(<CampaignOriginNote campaign={campaign({ origin: MEDIA })} />);
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
  });

  it("offers the retry when writing failed", () => {
    job = { id: "j1", status: "failed" };
    render(<CampaignOriginNote campaign={campaign({ origin: MEDIA })} />);
    expect(screen.getByRole("button", { name: "Write the post text" })).toBeTruthy();
  });

  it("counts one file", () => {
    render(<CampaignOriginNote campaign={campaign({ origin: { ...MEDIA, item_count: 1 } })} />);
    expect(screen.getByText("1 file")).toBeTruthy();
  });
});

describe("route helpers", () => {
  it("builds campaign and clips links", () => {
    expect(campaignHref("a b")).toBe("/campaigns/a%20b");
    expect(campaignHref("c", "j")).toBe("/campaigns/c?job_id=j");
    // Story 31.12 mounted the route at /clients/{clientId}/clips/{recordingId}.
    expect(clipsRecordingHref("c", "r")).toBe("/clients/c/clips/r");
    expect(clipsRecordingHref("a b", "r/1")).toBe("/clients/a%20b/clips/r%2F1");
    expect(clipsRecordingHref("c", "r", false)).toBeNull();
  });
});
