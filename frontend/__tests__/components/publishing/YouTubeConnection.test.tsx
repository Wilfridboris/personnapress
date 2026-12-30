/** The YouTube card and the "made for kids" question (Story 32-4, UX part A). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/api", async (importOriginal) => ({
  APIError: (await importOriginal<typeof import("@/lib/api")>()).APIError,
  publishingApi: {
    listConnections: vi.fn(),
    deleteConnection: vi.fn(),
    disconnectYouTube: vi.fn(),
    saveYouTubeMadeForKids: vi.fn(),
  },
  clientsApi: { get: vi.fn(async () => ({ id: "client-1", name: "Acme" })) },
}));
vi.mock("@/components/publishing/DeliveryTokensCard", () => ({ DeliveryTokensCard: () => null }));

import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { APIError, publishingApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { PlatformConnectionsResponse, PlatformConnectionStatus } from "@/lib/types";

const listConnections = vi.mocked(publishingApi.listConnections);
const save = vi.mocked(publishingApi.saveYouTubeMadeForKids);
const disconnect = vi.mocked(publishingApi.disconnectYouTube);
const CAMPAIGN = "22222222-3333-4444-8555-666666666666";

const channel: PlatformConnectionStatus = {
  platform: "youtube",
  connected: true,
  account_identifier: "Acme Studio",
  channel_id: "UC1",
  channel_title: "Acme Studio",
  channel_handle: "@acmestudio",
  made_for_kids: null,
  channel_shared: false,
  youtube_on_other_client: false,
  health: "connected",
  missing_permissions: [],
};

let server: PlatformConnectionsResponse;
const given = (over: Partial<PlatformConnectionStatus>, available = true) => {
  server = { items: [{ ...channel, ...over }], linkedin_org_posting_enabled: false, youtube_available: available };
};

function renderPage(props: Partial<React.ComponentProps<typeof PlatformConnectionsClient>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PlatformConnectionsClient clientId="client-1" {...props} />
    </QueryClientProvider>,
  );
}
const card = () => screen.findByRole("article", { name: "YouTube" });
const toasts = () => useUIStore.getState().toasts;
const at = (query: string) => window.history.pushState({}, "", `/clients/client-1/connections${query}`);

beforeEach(() => {
  vi.clearAllMocks();
  useUIStore.setState({ toasts: [] });
  given({});
  listConnections.mockImplementation(async () => server);
  save.mockImplementation(async (_client, made_for_kids) => {
    server = { ...server, items: [{ ...server.items[0], made_for_kids }] };
    return { made_for_kids };
  });
});
afterEach(() => at(""));

const TICK = "Google shows two boxes to tick. Tick both, so PersonPress can upload your Shorts and show which channel is connected.";

describe("the card", () => {
  it("says what connecting does, in the order the keyboard goes", async () => {
    given({ connected: false });
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent("Not connected");
    expect(youtube).toHaveTextContent(`Post Shorts to a YouTube channel.${TICK}`);
    expect(youtube).toHaveTextContent(
      "By connecting, you agree to the YouTube Terms of Service, opens in a new tab. Our Privacy Policy, opens in a new tab says what we store.",
    );
    const stops = [...youtube.querySelectorAll("a, button")];
    expect(stops.map((el) => el.textContent)).toEqual([
      "Google may show a warning first",
      "YouTube Terms of Service, opens in a new tab",
      "Privacy Policy, opens in a new tab",
      "Connect YouTube",
    ]);
    expect(stops.slice(1).map((el) => el.getAttribute("href"))).toEqual([
      "https://www.youtube.com/t/terms",
      "/privacy#youtube",
      "/api/auth/youtube?client_id=client-1&return_to=connections",
    ]);
    const warning = within(youtube).getByText(/choose Advanced/);
    expect(warning).not.toBeVisible();
    fireEvent.click(stops[0]);
    expect(warning).toBeVisible();
  });

  it("stands after Threads and before WordPress", async () => {
    renderPage();
    await card();
    const names = screen.getAllByRole("article").map((a) => a.querySelector("h2")!.textContent);
    expect(names.slice(4, 7)).toEqual(["Threads", "YouTube", "WordPress"]);
  });

  it("stays calm and offers nothing without keys on the server", async () => {
    given({ connected: false }, false);
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent(/Connecting YouTube is not available yet\.$/);
    expect(youtube.querySelector("a, button")).toBeNull();
  });

  it.each([
    [true, "Made for kids: Yes. Change"],
    [false, "Made for kids: No. Change"],
    [null, "Made for kids: not answered. Each YouTube post will ask. Answer now"],
  ])("shows the channel and its answer (%s)", async (made_for_kids, line) => {
    given({ made_for_kids });
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent("Acme Studio, @acmestudio");
    expect(youtube).toHaveTextContent(line);
    expect(within(youtube).queryByRole("link")).toBeNull();
  });

  it("names a channel without a handle by its title", async () => {
    given({ channel_handle: null });
    renderPage();
    expect(within(await card()).getByText("Acme Studio")).toBeInTheDocument();
  });

  it("asks to reconnect", async () => {
    given({ health: "reconnect_needed", reconnect_reason: "signed_out" });
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent(
      /Acme Studio, @acmestudioYouTube signed PersonPress out\.Google may show a warning first.*By connecting,/,
    );
    expect(within(youtube).getByRole("button", { name: "Google may show a warning first" })).toBeInTheDocument();
    expect(youtube).not.toHaveTextContent("Made for kids");
    expect(within(youtube).getByRole("link", { name: "Reconnect YouTube" })).toBeInTheDocument();
  });

  it("says which box was not ticked", async () => {
    given({ health: "missing_permission", missing_permissions: ["upload videos to YouTube"] });
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent(`Not allowed yet: upload videos to YouTube. Reconnect YouTube to allow it.${TICK}`);
    expect(youtube).not.toHaveTextContent("Made for kids");
  });

  it("offers only Disconnect once the keys are gone", async () => {
    given({ health: "reconnect_needed", reconnect_reason: "expired" }, false);
    renderPage();
    const youtube = await card();
    expect(youtube).toHaveTextContent("Reconnecting YouTube is not available right now.");
    expect(within(youtube).queryByRole("link")).toBeNull();
    expect(within(youtube).getAllByRole("button")).toHaveLength(1);
  });
});

describe("changing the answer on the card", () => {
  it("opens on the choice, saves it for this channel and gives the focus back", async () => {
    given({ made_for_kids: false });
    renderPage();
    const change = within(await card()).getByRole("button", { name: "Change" });
    expect(change).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(change);
    expect(change).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("radio", { name: "No, not made for kids" })).toHaveFocus();
    expect(screen.getByText("Shorts already on YouTube do not change. Posts where you chose an answer keep it.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: "Yes, made for kids" }));
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    await waitFor(() => expect(screen.queryByRole("radiogroup")).toBeNull());
    expect(save).toHaveBeenCalledWith("client-1", true, "UC1");
    expect(change).toHaveFocus();
    expect(await card()).toHaveTextContent("Made for kids: Yes.");
    expect(toasts().map((t) => t.message)).toEqual(["Answer saved."]);
  });

  it("saves nothing without a choice or after Cancel", async () => {
    renderPage();
    const open = within(await card()).getByRole("button", { name: "Answer now" });
    fireEvent.click(open);
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose No or Yes, or choose Cancel.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("radiogroup")).toBeNull();
    expect(open).toHaveFocus();
    expect(save).not.toHaveBeenCalled();
  });
});

const CHANGED = new APIError("Another channel is connected now.", "YOUTUBE_CHANNEL_CHANGED", 409);
/** The save is refused because the list names another channel by now. */
const changesMeanwhile = (made_for_kids: boolean | null) =>
  save.mockImplementationOnce(async () => {
    given({ channel_id: "UC2", channel_title: "Beta", channel_handle: "@beta", made_for_kids });
    throw CHANGED;
  });
const checked = () =>
  screen.getAllByRole("radio").filter((r) => r.getAttribute("aria-checked") === "true").map((r) => r.textContent);

describe("a channel that changes while the question is open", () => {
  it.each([
    [null, []],
    [true, [expect.stringContaining("Yes, made for kids")]],
  ])("the card starts again from the answer of the new one (%s)", async (known, chosen) => {
    given({ made_for_kids: false });
    renderPage();
    fireEvent.click(within(await card()).getByRole("button", { name: "Change" }));
    changesMeanwhile(known);
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    await waitFor(async () => expect(await card()).toHaveTextContent("Beta, @beta"));
    expect(checked()).toEqual(chosen);
    expect(screen.getByText("Another channel is connected now.")).toBeInTheDocument();
  });

  it.each([
    [null, []],
    [false, [expect.stringContaining("No, not made for kids")]],
  ])("the dialog starts again from the answer of the new one (%s)", async (known, chosen) => {
    at("?youtube_setup=1");
    renderPage();
    const box = await screen.findByRole("dialog");
    fireEvent.click(within(box).getByRole("radio", { name: "Yes, made for kids" }));
    changesMeanwhile(known);
    fireEvent.click(within(box).getByRole("button", { name: "Save answer" }));
    await waitFor(() => expect(box).toHaveAccessibleDescription("Connected: Beta, @beta"));
    expect(checked()).toEqual(chosen);
    expect(within(box).getByText("Another channel is connected now.")).toBeInTheDocument();

    fireEvent.click(within(box).getByRole("radio", { name: "No, not made for kids" }));
    fireEvent.click(within(box).getByRole("button", { name: "Save answer" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(save).toHaveBeenLastCalledWith("client-1", false, "UC2");
  });
});

describe("while the answer is being saved", () => {
  let finish: () => void;
  beforeEach(() => {
    save.mockImplementationOnce(
      () => new Promise((resolve) => (finish = () => resolve({ made_for_kids: false }))),
    );
  });

  it("the dialog cannot be closed", async () => {
    at("?youtube_setup=1");
    renderPage();
    const box = await screen.findByRole("dialog");
    fireEvent.click(within(box).getAllByRole("radio")[0]);
    fireEvent.click(within(box).getByRole("button", { name: "Save answer" }));
    expect(within(box).getByRole("button", { name: "Close dialog" })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(box.querySelector('[aria-hidden="true"]')!);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(toasts()).toHaveLength(0);
    finish();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("the card cannot be folded", async () => {
    given({ made_for_kids: false });
    renderPage();
    const change = within(await card()).getByRole("button", { name: "Change" });
    fireEvent.click(change);
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    expect(change).toBeDisabled();
    finish();
    await waitFor(() => expect(screen.queryByRole("radiogroup")).toBeNull());
    expect(change).toBeEnabled();
    expect(change).toHaveFocus();
  });
});

describe("the question after Google", () => {
  const dialog = () => screen.findByRole("dialog", { name: "Is this channel made for kids?" });

  it("asks with nothing chosen, described by the channel", async () => {
    at("?youtube_setup=1");
    renderPage();
    const box = await dialog();
    expect(box).toHaveAccessibleDescription("Connected: Acme Studio, @acmestudio");
    for (const radio of within(box).getAllByRole("radio")) expect(radio).toHaveAttribute("aria-checked", "false");
    expect(within(box).getAllByRole("radio")[0]).toHaveFocus();
    expect(within(box).getByRole("link", { name: "How to decide, on YouTube Help, opens in a new tab" })).toHaveAttribute(
      "href",
      "https://support.google.com/youtube/answer/9528076",
    );
    expect(box).not.toHaveTextContent("old channel");
    // Its "Connected:" line says it already.
    expect(toasts()).toHaveLength(0);
  });

  it("names a different channel", async () => {
    at("?youtube_setup=changed");
    renderPage();
    expect(await dialog()).toHaveAccessibleDescription(
      "Connected to a different channel: Acme Studio, @acmestudio. Scheduled Shorts will go there.",
    );
    const box = screen.getByRole("dialog");
    expect(box).toHaveTextContent(
      "If no client uses the old channel any more, you can remove its access in your Google account.",
    );
    expect(within(box).getByRole("link", { name: "Open Google account, opens in a new tab" })).toHaveAttribute(
      "href",
      "https://security.google.com/settings/security/permissions",
    );
  });

  it("wants a choice before it saves", async () => {
    at("?youtube_setup=1");
    renderPage();
    const box = await dialog();
    const button = within(box).getByRole("button", { name: "Save answer" });
    button.focus();
    fireEvent.click(button);
    expect(within(box).getByRole("alert")).toHaveTextContent("Choose No or Yes, or choose Answer later.");
    expect(within(box).getAllByRole("radio")[0]).toHaveFocus();
    expect(save).not.toHaveBeenCalled();
  });

  it("saves and stays on Connections, with the focus on the card", async () => {
    at("?tab=connections&youtube_setup=1");
    const navigate = vi.fn();
    renderPage({ navigate });
    fireEvent.click(within(await dialog()).getByRole("radio", { name: "No, not made for kids" }));
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(save).toHaveBeenCalledWith("client-1", false, "UC1");
    expect(toasts().map((t) => t.message)).toEqual(["YouTube connected."]);
    expect(window.location.search).toBe("?tab=connections");
    expect(within(await card()).getByRole("heading", { name: "YouTube" })).toHaveFocus();
    expect(await card()).toHaveTextContent("Made for kids: No.");
    expect(navigate).not.toHaveBeenCalled();
  });

  it("keeps the dialog open when saving fails", async () => {
    save.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    at("?youtube_setup=1");
    renderPage();
    fireEvent.click(within(await dialog()).getByRole("radio", { name: "Yes, made for kids" }));
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    expect(await screen.findByText("Could not save your answer. Try again.")).toBeInTheDocument();
    save.mockRejectedValueOnce(new APIError("Another channel is connected now.", "YOUTUBE_CHANNEL_CHANGED", 409));
    fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
    expect(await screen.findByText("Another channel is connected now.")).toBeInTheDocument();
  });

  const media = "/campaigns/new/media?step=2&client=client-1&connected=youtube";
  it.each([
    ["Save answer", { returnTo: "media" as const }, media],
    ["Answer later", { returnTo: "media" as const }, media],
    ["Close dialog", { returnTo: "media" as const }, media],
    ["Escape", { returnTo: "campaign" as const, campaignId: CAMPAIGN }, `/campaigns/${CAMPAIGN}?connected=youtube`],
  ])("%s goes on to where the visit started", async (how, props, target) => {
    at("?youtube_setup=1");
    const navigate = vi.fn();
    renderPage({ ...props, navigate });
    const box = await dialog();
    if (how === "Save answer") fireEvent.click(within(box).getAllByRole("radio")[0]);
    if (how === "Escape") fireEvent.keyDown(document, { key: "Escape" });
    else fireEvent.click(within(box).getByRole("button", { name: how }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(target));
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledTimes(how === "Save answer" ? 1 : 0);
    // The next page shows the toast, and coming back does not ask again.
    expect(toasts()).toHaveLength(0);
    expect(window.location.search).toBe("");
  });

  it.each([
    ["the list does not load", () => listConnections.mockRejectedValue(new Error("down"))],
    ["it is answered already", () => given({ made_for_kids: true })],
    ["uploads are not allowed", () => given({ health: "missing_permission" })],
  ])("is not asked when %s", async (_case, arrange) => {
    arrange();
    at("?youtube_setup=1");
    renderPage();
    await waitFor(() => expect(toasts().map((t) => t.message)).toEqual(["YouTube connected."]));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(window.location.search).toBe("");
  });

  it.each([
    ["on Connections", {}],
    ["from Post my media", { returnTo: "media" as const }],
  ])("says and does nothing when YouTube is not connected after all, %s", async (_case, props) => {
    given({ connected: false });
    at("?youtube_setup=1");
    const navigate = vi.fn();
    renderPage({ ...props, navigate });
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(await card()).toHaveTextContent("Not connected");
    expect(toasts()).toHaveLength(0);
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says that it is another channel also when PersonPress cannot upload", async () => {
    given({ health: "missing_permission", missing_permissions: ["upload videos to YouTube"] });
    at("?youtube_setup=no_upload_changed");
    renderPage();
    await card();
    expect(toasts()).toMatchObject([
      {
        message:
          "YouTube is connected, but PersonPress cannot upload yet. Reconnect and tick both boxes. This is a different channel from the one connected before.",
        duration: null,
      },
    ]);
    expect(window.location.search).toBe("");
  });

  it("warns until closed when PersonPress cannot upload, and keeps the way back", async () => {
    given({ health: "missing_permission", missing_permissions: ["upload videos to YouTube"] });
    at("?youtube_setup=no_upload&return_to=media");
    const navigate = vi.fn();
    renderPage({ returnTo: "media", navigate });
    await card();
    expect(toasts()).toMatchObject([
      {
        message: "YouTube is connected, but PersonPress cannot upload yet. Reconnect and tick both boxes.",
        type: "info",
        duration: null,
      },
    ]);
    expect(window.location.search).toBe("?return_to=media");
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says YouTube connected after a reconnect with nothing to ask", async () => {
    at("?success=youtube");
    renderPage();
    await waitFor(() => expect(toasts().map((t) => t.message)).toEqual(["YouTube connected."]));
  });
});

describe("disconnecting", () => {
  const open = async () => {
    fireEvent.click(within(await card()).getByRole("button", { name: "Disconnect YouTube" }));
    return screen.findByRole("dialog", { name: "Disconnect YouTube?" });
  };
  const lines = (box: HTMLElement) => within(box).getAllByRole("listitem").map((li) => li.textContent);
  const LOST =
    "PersonPress gives up its access at Google at once, and deletes the access token, the channel name and your made for kids answer.";

  it.each([
    [{}, [LOST, "Shorts already on YouTube stay there."]],
    [
      { youtube_on_other_client: true },
      [
        LOST,
        "Shorts already on YouTube stay there.",
        "If another client uses the same Google account, its YouTube connection may need reconnecting.",
      ],
    ],
    [
      { youtube_on_other_client: true, channel_shared: true },
      [
        "Another client uses this channel, so PersonPress keeps its access at Google for that client.",
        "Shorts already on YouTube stay there.",
      ],
    ],
  ])("says what goes and what stays (%o)", async (over, expected) => {
    given(over);
    renderPage();
    expect(lines(await open())).toEqual(["Scheduled posts to YouTube will not go out.", ...expected]);
  });

  it.each([
    ["revoked", 0],
    ["kept", 0],
    ["not_confirmed", 1],
  ] as const)("when Google answers %s", async (google, warnings) => {
    renderPage();
    const box = await open();
    disconnect.mockImplementation(async () => {
      given({ connected: false });
      return { google };
    });
    fireEvent.click(within(box).getByRole("button", { name: "Disconnect YouTube" }));
    expect(await screen.findByRole("link", { name: "Connect YouTube" })).toBeInTheDocument();
    expect(publishingApi.deleteConnection).not.toHaveBeenCalled();
    expect(within(await card()).getByRole("heading", { name: "YouTube" })).toHaveFocus();
    expect(toasts()).toHaveLength(warnings);
    if (warnings) {
      expect(toasts()[0]).toMatchObject({
        message: "YouTube is disconnected here, but Google did not confirm. Remove PersonPress in your Google account too.",
        type: "info",
        duration: null,
        action: { label: "Open Google account", href: "https://security.google.com/settings/security/permissions" },
      });
    }
  });

  it("is done when the connection was gone already", async () => {
    renderPage();
    const box = await open();
    disconnect.mockImplementation(async () => {
      given({ connected: false });
      throw new APIError("Connection not found.", "NOT_FOUND", 404);
    });
    fireEvent.click(within(box).getByRole("button", { name: "Disconnect YouTube" }));
    expect(await screen.findByRole("link", { name: "Connect YouTube" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(toasts()).toHaveLength(0);
  });

  it("gives the focus back to Disconnect after Cancel, and says when it failed", async () => {
    renderPage();
    const box = await open();
    disconnect.mockRejectedValue(new Error("Internal Server Error"));
    fireEvent.click(within(box).getByRole("button", { name: "Disconnect YouTube" }));
    expect(await within(box).findByRole("alert")).toHaveTextContent("Could not disconnect. Try again.");
    fireEvent.click(within(box).getByRole("button", { name: "Cancel" }));
    expect(within(await card()).getByRole("button", { name: "Disconnect YouTube" })).toHaveFocus();
  });
});
