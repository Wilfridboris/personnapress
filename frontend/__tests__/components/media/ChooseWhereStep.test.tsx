/** Batch 10 (s30): "Choose where it goes", step 2 of "Post my media". */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { useState, type ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { APIError } from "@/lib/api";
import { CONNECTED_PROVIDERS } from "@/lib/oauthState";
import type { MediaPlanResponse } from "@/lib/types";

const push = vi.fn();
const replace = vi.fn();
let params = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace, refresh: vi.fn() }),
  useSearchParams: () => params,
}));

import { ChooseWhereStep, orList, postingLine, writePostsReason } from "@/components/media/ChooseWhereStep";
import { batchKey, choicesStorageKey, readMediaChoices, writeMediaChoices } from "@/lib/mediaChoicesSession";

const BANNED = /[—]|--|!|[\u{1F300}-\u{1FAFF}]/u;

const PLAN: MediaPlanResponse = {
  platforms: [
    {
      platform: "instagram",
      label: "Instagram",
      chosen_format: "reel",
      formats: [
        { post_format: "reel", label: "Reel" },
        { post_format: "story", label: "Story" },
      ],
      text_only: false,
      reason: null,
    },
    {
      platform: "linkedin",
      label: "LinkedIn",
      chosen_format: "video",
      formats: [{ post_format: "video", label: "Video" }],
      text_only: true,
      reason: null,
    },
    {
      platform: "threads",
      label: "Threads",
      chosen_format: null,
      formats: [],
      text_only: true,
      reason: "Threads: this video is 6:10; Threads takes up to 5:00.",
    },
    {
      platform: "x",
      label: "X",
      chosen_format: null,
      formats: [],
      text_only: false,
      reason: "X: this video is too long.",
    },
  ],
  unconnected: [
    { platform: "facebook_page", label: "Facebook" },
    { platform: "tiktok", label: "TikTok" },
  ],
};

let invalidate: ReturnType<typeof vi.fn>;
function Wrapper({ children }: { children: ReactNode }) {
  const [qc] = useState(() => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.invalidateQueries = invalidate as never;
    return client;
  });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function fakeStaging(over: Record<string, unknown> = {}) {
  return {
    readyTokens: ["tok-1"],
    readyItems: [{ key: "a", kind: "video", state: "ready", token: "tok-1" }],
    items: [{ key: "a", kind: "video", state: "ready" }],
    processingCount: 0,
    markExpired: vi.fn(),
    clear: vi.fn(),
    ...over,
  };
}

function setup(opts: { staging?: Record<string, unknown>; plan?: MediaPlanResponse | Error; create?: () => Promise<unknown> } = {}) {
  const api = {
    plan: vi.fn(async () => {
      if (opts.plan instanceof Error) throw opts.plan;
      return opts.plan ?? PLAN;
    }),
    create: vi.fn(opts.create ?? (async () => ({ campaign_id: "camp-1", job_id: "job-1" }))),
  };
  const staging = fakeStaging(opts.staging);
  const onBack = vi.fn();
  const announce = vi.fn();
  const utils = render(
    <ChooseWhereStep
      clientId="c1"
      staging={staging as never}
      onBack={onBack}
      headingRef={{ current: null }}
      announce={announce}
      api={api as never}
    />,
    { wrapper: Wrapper },
  );
  return { ...utils, api, staging, onBack, announce };
}

const platforms = () => screen.getByRole("group", { name: "Platforms" });
const option = (name: RegExp | string) => within(platforms()).getByRole("checkbox", { name });

beforeEach(() => {
  sessionStorage.clear();
  push.mockReset();
  replace.mockReset();
  params = new URLSearchParams();
  invalidate = vi.fn(async () => undefined);
});

describe("ChooseWhereStep", () => {
  it("ticks the platforms the media fits with the chosen format and gives the reason for the rest", async () => {
    const { api } = setup();
    await screen.findByRole("group", { name: "Platforms" });
    expect(api.plan).toHaveBeenCalledWith("c1", ["tok-1"]);
    expect(screen.getByRole("heading", { level: 2, name: "Choose where it goes" })).toBeInTheDocument();

    expect(option("Instagram, Reel")).toHaveAttribute("aria-checked", "true");
    expect(option("LinkedIn, Video")).toHaveAttribute("aria-checked", "true");
    const threads = option("Threads, Text only");
    expect(threads).toHaveAttribute("aria-checked", "false");
    expect(threads).not.toHaveAttribute("aria-disabled");
    expect(threads).toHaveAccessibleDescription("Threads: this video is 6:10; Threads takes up to 5:00.");
    const x = option("X");
    expect(x).toHaveAttribute("aria-disabled", "true");
    expect(x).toHaveAccessibleDescription("X: this video is too long.");

    // One format choice only where more than one fits.
    expect(screen.getByRole("radiogroup", { name: "Instagram format" })).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup", { name: "LinkedIn format" })).toBeNull();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("shows YouTube as a Short, or not choosable with the server's reason (Story 32-6)", async () => {
    const youtube = { platform: "youtube", label: "YouTube", text_only: false };
    const fits = { ...youtube, chosen_format: "short", formats: [{ post_format: "short", label: "Short" }], reason: null };
    const first = setup({ plan: { platforms: [fits], unconnected: [] } as MediaPlanResponse });
    await screen.findByRole("group", { name: "Platforms" });
    expect(option("YouTube, Short")).not.toHaveAttribute("aria-disabled");
    first.unmount();

    const none = { ...youtube, chosen_format: null, formats: [], reason: "A Short needs a video." };
    setup({ plan: { platforms: [none], unconnected: [] } as MediaPlanResponse });
    await screen.findByRole("group", { name: "Platforms" });
    expect(option("YouTube")).toHaveAttribute("aria-disabled", "true");
    expect(option("YouTube")).toHaveAccessibleDescription("A Short needs a video.");
  });

  it("links the unconnected platforms to Connections with the media return", async () => {
    setup();
    const link = await screen.findByRole("link", { name: "Connect Facebook or TikTok" });
    expect(link).toHaveAttribute("href", "/clients/c1/connections?return_to=media");
    expect(link.parentElement).toHaveTextContent("Connect Facebook or TikTok to post there.");
  });

  it("writes posts with the chosen formats, text only platforms and the note, then opens the Campaign", async () => {
    const { api, staging, announce } = setup();
    await screen.findByRole("group", { name: "Platforms" });

    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Instagram format" })).getByRole("radio", { name: "Story" }));
    expect(option("Instagram, Story")).toHaveAttribute("aria-checked", "true");
    fireEvent.click(option("Threads, Text only"));
    fireEvent.change(screen.getByLabelText("Anything to say about it?"), { target: { value: "  Spring launch day  " } });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });

    expect(api.create).toHaveBeenCalledWith("c1", {
      items: ["tok-1"],
      platforms: [
        { platform: "instagram", post_format: "story" },
        { platform: "linkedin", post_format: "video" },
      ],
      text_only: ["threads"],
      note: "Spring launch day",
    });
    expect(staging.clear).toHaveBeenCalled();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
    expect(push).toHaveBeenCalledWith("/campaigns/camp-1");
    expect(announce).toHaveBeenCalledWith(expect.stringContaining("Campaign made"));
    expect(sessionStorage.getItem(choicesStorageKey("c1"))).toBeNull();
  });

  it("shows Writing posts and sends one request while it runs", async () => {
    let resolve!: (v: unknown) => void;
    const { api } = setup({ create: () => new Promise((r) => (resolve = r)) });
    await screen.findByRole("group", { name: "Platforms" });
    const button = screen.getByRole("button", { name: "Write posts" });
    fireEvent.click(button);
    expect(await screen.findByText("Writing posts")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Writing posts/ }));
    expect(api.create).toHaveBeenCalledTimes(1);
    await act(async () => resolve({ campaign_id: "camp-2", job_id: "j" }));
    expect(push).toHaveBeenCalledWith("/campaigns/camp-2");
  });

  it("explains why Write posts is unavailable when no platform takes the media", async () => {
    const { api } = setup();
    await screen.findByRole("group", { name: "Platforms" });
    fireEvent.click(option("Instagram, Reel"));
    fireEvent.click(option("LinkedIn, Video"));
    fireEvent.click(option("Threads, Text only"));
    const button = screen.getByRole("button", { name: "Write posts" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("Choose at least one platform that takes the media.")).toBeInTheDocument();
    fireEvent.click(button);
    expect(api.create).not.toHaveBeenCalled();
  });

  it("keeps the choices and the note for the trip to Connections", async () => {
    const first = setup();
    await screen.findByRole("group", { name: "Platforms" });
    fireEvent.click(option("LinkedIn, Video"));
    fireEvent.change(screen.getByLabelText("Anything to say about it?"), { target: { value: "Behind the scenes" } });
    expect(readMediaChoices("c1", batchKey(["tok-1"]))).toEqual({ picked: { linkedin: false }, formats: {}, note: "Behind the scenes" });
    first.unmount();

    setup();
    await screen.findByRole("group", { name: "Platforms" });
    expect(option("LinkedIn, Video")).toHaveAttribute("aria-checked", "false");
    expect(option("Instagram, Reel")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Anything to say about it?")).toHaveValue("Behind the scenes");
  });

  it("shows the counter near the note limit", async () => {
    setup();
    await screen.findByRole("group", { name: "Platforms" });
    const note = screen.getByLabelText("Anything to say about it?");
    expect(note).toHaveAttribute("maxLength", "2000");
    fireEvent.change(note, { target: { value: "a".repeat(100) } });
    expect(screen.queryByText("100 / 2,000")).toBeNull();
    fireEvent.change(note, { target: { value: "a".repeat(1900) } });
    expect(screen.getByText("1,900 / 2,000")).toBeInTheDocument();
  });

  it("says the Campaign limit was reached, with See plans, and creates nothing", async () => {
    setup({
      create: async () => {
        throw new APIError("You've reached your 10-campaign limit for this billing cycle.", "CAMPAIGN_LIMIT_EXCEEDED", 400);
      },
    });
    await screen.findByRole("group", { name: "Platforms" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });
    expect(screen.getByText("Campaign limit reached.")).toBeInTheDocument();
    expect(screen.getByText(/10-campaign limit for this billing cycle\. Nothing was created\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
    expect(push).not.toHaveBeenCalled();
    // The button works again.
    expect(screen.getByRole("button", { name: "Write posts" })).not.toHaveAttribute("aria-busy", "true");
  });

  it("says the trial ended with See plans", async () => {
    setup({
      create: async () => {
        throw new APIError("Subscribe to create campaigns.", "TRIAL_EXPIRED", 403);
      },
    });
    await screen.findByRole("group", { name: "Platforms" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });
    expect(screen.getByText("Your trial has ended.")).toBeInTheDocument();
    expect(screen.getByText("Subscribe to create campaigns. Nothing was created.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toBeInTheDocument();
  });

  it.each([
    [
      "PAYMENT_DUE",
      "Payment due.",
      "Your last payment did not go through. Update your payment details to create campaigns.",
      "Update payment",
      "/account#billing",
    ],
    [
      "PLAN_CANCELED",
      "Your plan is canceled.",
      "Your plan is canceled. To create campaigns, choose a plan.",
      "See plans",
      "/account#choose-plan",
    ],
  ])("says what a %s refusal means with its action", async (code, title, message, label, href) => {
    setup({
      create: async () => {
        throw new APIError(message, code, 403);
      },
    });
    await screen.findByRole("group", { name: "Platforms" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(screen.getByText(`${message} Nothing was created.`)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
    expect(push).not.toHaveBeenCalled();
  });

  it("drops exactly the files a 410 names on create and offers the way back", async () => {
    const { staging, onBack } = setup({
      staging: { readyTokens: ["tok-1", "tok-2", "tok-3"] },
      create: async () => {
        throw new APIError("This file expired. Add it again.", "STAGED_FILE_EXPIRED", 410, { tokens: ["tok-1", "tok-3"] });
      },
    });
    await screen.findByRole("group", { name: "Platforms" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });
    expect(staging.markExpired).toHaveBeenCalledWith(["tok-1", "tok-3"]);
    expect(screen.getByRole("alert")).toHaveTextContent("2 files expired before they could be posted. Go back and add them again.");
    fireEvent.click(screen.getByRole("button", { name: "Back to Add media" }));
    expect(onBack).toHaveBeenCalled();
  });

  it("checks the platforms again when a choice no longer fits", async () => {
    const { api } = setup({
      create: async () => {
        throw new APIError("Threads is not connected any more.", "PLATFORM_NOT_CONNECTED", 422);
      },
    });
    await screen.findByRole("group", { name: "Platforms" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Write posts" }));
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Threads is not connected any more. The platforms were checked again.");
    await waitFor(() => expect(api.plan).toHaveBeenCalledTimes(2));
  });

  it("refuses another Client's files from the plan with the way back", async () => {
    const { onBack } = setup({
      plan: new APIError("This file belongs to another account or Client. Add it again.", "STAGED_FILE_FORBIDDEN", 403),
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("This file belongs to another account or Client.");
    expect(screen.queryByRole("group", { name: "Platforms" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back to Add media" }));
    expect(onBack).toHaveBeenCalled();
  });

  it("drops the expired files the plan names", async () => {
    const { staging } = setup({
      plan: new APIError("This file expired. Add it again.", "STAGED_FILE_EXPIRED", 410, { tokens: ["tok-1"] }),
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("A file expired before it could be posted. Go back and add it again.");
    expect(staging.markExpired).toHaveBeenCalledWith(["tok-1"]);
    expect(screen.getByRole("button", { name: "Back to Add media" })).toBeInTheDocument();
  });

  it("falls back to the files past their time when a 410 names none", async () => {
    const { staging } = setup({ plan: new APIError("This file expired. Add it again.", "STAGED_FILE_EXPIRED", 410) });
    await screen.findByRole("alert");
    expect(staging.markExpired).toHaveBeenCalledWith();
  });

  it("ignores choices saved for another batch of files", async () => {
    writeMediaChoices("c1", batchKey(["old-token"]), { picked: { instagram: false }, formats: {}, note: "Old note" });
    setup();
    await screen.findByRole("group", { name: "Platforms" });
    expect(option("Instagram, Reel")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Anything to say about it?")).toHaveValue("");
  });

  it("restores choices saved for the same files in another order", async () => {
    writeMediaChoices("c1", batchKey(["tok-2", "tok-1"]), { picked: { instagram: false }, formats: {}, note: "" });
    setup({ staging: { readyTokens: ["tok-1", "tok-2"] } });
    await screen.findByRole("group", { name: "Platforms" });
    expect(option("Instagram, Reel")).toHaveAttribute("aria-checked", "false");
  });

  it("says which platform a sign-in connected, then keeps a plain step 2 address", async () => {
    params = new URLSearchParams("step=2&client=c1&connected=threads");
    setup();
    expect(await screen.findByText("Threads is connected.")).toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/campaigns/new/media?step=2", { scroll: false });
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Threads is connected.")).toBeNull();
  });

  it.each([...CONNECTED_PROVIDERS])("has a line for a sign-in with %s", async (provider) => {
    params = new URLSearchParams(`step=2&client=c1&connected=${provider}`);
    setup();
    const line = { x: "X is", linkedin: "LinkedIn is", meta: "Facebook and Instagram are", threads: "Threads is", youtube: "YouTube is" }[
      provider
    ];
    expect(await screen.findByText(`${line} connected.`)).toBeInTheDocument();
  });

  it("ignores an unknown connected value", async () => {
    params = new URLSearchParams("step=2&connected=%3Cb%3E");
    setup();
    await screen.findByRole("group", { name: "Platforms" });
    expect(screen.queryByText(/is connected/)).toBeNull();
  });

  it("offers Try again when the plan could not be loaded", async () => {
    const { api } = setup({ plan: new Error("network") });
    expect(await screen.findByRole("alert")).toHaveTextContent("Where this media can go could not be checked. Try again.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.plan).toHaveBeenCalledTimes(2));
  });

  it("waits for a video that is still being checked", async () => {
    setup({ staging: { processingCount: 1 } });
    await screen.findByRole("group", { name: "Platforms" });
    expect(
      screen.getByText("Posting 1 video. A video is still being checked; it joins when it is ready."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Write posts" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("Wait until the video is checked.")).toBeInTheDocument();
  });

  it("says so when only a video being checked is staged, without planning", () => {
    const { api } = setup({ staging: { readyTokens: [], items: [{ key: "a", kind: "video", state: "processing" }], processingCount: 1 } });
    expect(screen.getByText("Your video is still being checked. The platforms show here when it is ready.")).toBeInTheDocument();
    expect(api.plan).not.toHaveBeenCalled();
  });
});

describe("ChooseWhereStep helpers", () => {
  it("counts only the files that will be sent", () => {
    const item = (kind: string) => ({ kind }) as never;
    expect(postingLine({ readyItems: [item("image"), item("image"), item("video")], processingCount: 0 })).toBe(
      "Posting 2 images and 1 video.",
    );
    expect(postingLine({ readyItems: [item("image")], processingCount: 2 })).toBe(
      "Posting 1 image. 2 videos are still being checked; they join when they are ready.",
    );
    expect(postingLine({ readyItems: [], processingCount: 1 })).toBeNull();
  });

  it("joins platform names with or", () => {
    expect(orList(["Facebook"])).toBe("Facebook");
    expect(orList(["Facebook", "Threads"])).toBe("Facebook or Threads");
    expect(orList(["X", "Facebook", "Threads"])).toBe("X, Facebook or Threads");
  });

  it("names why Write posts waits", () => {
    expect(writePostsReason([], { picked: {} }, 0)).toBe("Connect a platform to post this media.");
    expect(writePostsReason([PLAN.platforms[3]], { picked: {} }, 0)).toMatch(/None of your connected platforms/);
    expect(writePostsReason(PLAN.platforms, { picked: {} }, 2)).toBe("Wait until the 2 videos are checked.");
    expect(writePostsReason(PLAN.platforms, { picked: {} }, 0)).toBeUndefined();
  });
});
