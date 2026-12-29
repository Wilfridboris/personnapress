import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { AiAgentsClient } from "@/app/(app)/account/ai-agents/AiAgentsClient";
import { ToastContainer } from "@/components/ui/Toast";
import { APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { AgentToken, ConnectedApp } from "@/lib/types";
import { expectNoSeriousViolations } from "../../a11y/axe";

const api = vi.hoisted(() => ({ tokens: vi.fn(), list: vi.fn(), disconnect: vi.fn(), plan: vi.fn() }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  agentTokensApi: { list: api.tokens },
  connectedAppsApi: { list: api.list, disconnect: api.disconnect },
  subscriptionsApi: { getMe: api.plan },
}));

const HOST = `${"long-name-".repeat(5)}.example.com`;
function app(id: string, overrides: Partial<ConnectedApp> = {}): ConnectedApp {
  return {
    id,
    name: `App ${id}`,
    redirect: { kind: "web", host: "chatgpt.com" },
    scope: "draft",
    created_at: "2026-12-12T10:00:00",
    last_used_at: new Date().toISOString().replace("Z", ""),
    expired: false,
    ...overrides,
  };
}
const TOKEN: AgentToken = {
  id: "t", name: "My token", token_prefix: "ppa_k3Jd", scope: "draft", expires_at: null, revoked_at: null, last_used_at: null, created_at: "2026-12-01T00:00:00",
};

let user: ReturnType<typeof userEvent.setup>;

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
function show(client = newClient()) {
  return render(
    <QueryClientProvider client={client}>
      <main>
        <AiAgentsClient initialApp={null} />
      </main>
      <ToastContainer />
    </QueryClientProvider>,
  );
}
const section = () => screen.getByRole("region", { name: "Connected apps" });
const heading = () => screen.getByRole("heading", { name: "Connected apps" });
const row = async (name: string) => (await within(section()).findByRole("heading", { level: 3, name })).closest("li")!;

beforeEach(() => {
  vi.resetAllMocks();
  user = userEvent.setup();
  api.tokens.mockResolvedValue({ items: [TOKEN] });
  api.list.mockResolvedValue({ items: [app("a"), app("b", { scope: "full" })] });
  api.disconnect.mockResolvedValue(undefined);
  api.plan.mockResolvedValue({ status: "active" });
  useUIStore.setState({ toasts: [] });
});
afterEach(() => onlineManager.setOnline(true));

describe("the list", () => {
  it("is asked for again each time the page opens", async () => {
    const client = newClient();
    const first = show(client);
    await row("App a");
    first.unmount();
    api.list.mockResolvedValue({ items: [app("c")] });
    show(client);
    expect(await row("App c")).toBeInTheDocument();
    expect(within(section()).queryByRole("heading", { name: "App a" })).toBeNull();
  });

  it("3a: shows name, host, level, connected date and last use, two sign-ins of one app as two rows", async () => {
    api.list.mockResolvedValue({
      items: [app("a", { name: "ChatGPT" }), app("b", { name: "ChatGPT", scope: "full", created_at: "2026-12-10T10:00:00", last_used_at: null })],
    });
    const { container } = show();
    const rows = await within(section()).findAllByRole("listitem");
    expect(rows[0]).toHaveTextContent(/^ChatGPTDraft onlySends you back to chatgpt\.com\. Connected 12 Dec 2026\. Last used today\. Disconnect$/);
    expect(rows[1]).toHaveTextContent(/^ChatGPTFull access.*Connected 10 Dec 2026\. Not used yet\./);
    expect(section()).toHaveTextContent("AI apps you allowed by signing in to PersonPress. Resetting your password disconnects every app.");
    expect(section()).toHaveTextContent("To change what an app can do, disconnect it and connect it again.");
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("3c: a name with markup is text, and a long host is never cut", async () => {
    api.list.mockResolvedValue({ items: [app("a", { name: "<b>PersonPress</b>", redirect: { kind: "web", host: HOST } })] });
    show();
    const item = await row("<b>PersonPress</b>");
    expect(item.querySelector("b")).toBeNull();
    expect(item).toHaveTextContent(`Sends you back to ${HOST}`);
    expect(item.innerHTML).not.toMatch(/truncate|line-clamp/);
  });

  it("names a place that is no website, and an app without a name", async () => {
    api.list.mockResolvedValue({
      items: [app("a", { redirect: { kind: "computer", host: "localhost:41" } }), app("b", { name: null, redirect: { kind: "app", host: "cursor" } })],
    });
    show();
    expect(await row("App a")).toHaveTextContent("Sends you back to an app on this computer.");
    expect(await row("Unnamed app")).toHaveTextContent("Sends you back to an app on this device (cursor).");
  });

  it("says when there are none", async () => {
    api.list.mockResolvedValue({ items: [] });
    show();
    expect(await screen.findByText("No connected apps. Choose your AI app above to connect one.")).toBeInTheDocument();
    expect(screen.queryByText(/To change what an app can do/)).toBeNull();
  });

  it("3d: fails without hiding the tokens, and the other way round", async () => {
    api.list.mockRejectedValue(new Error("boom"));
    const first = show();
    expect(screen.getByText("Loading Connected apps")).toBeInTheDocument();
    expect(await within(section()).findByRole("alert")).toHaveTextContent("We could not load your connected apps.");
    expect(await screen.findByRole("heading", { name: "My token" })).toBeInTheDocument();
    api.list.mockResolvedValue({ items: [app("a")] });
    await user.click(within(section()).getByRole("button", { name: "Try again" }));
    await row("App a");
    first.unmount();

    api.tokens.mockRejectedValue(new Error("boom"));
    show();
    await row("App a");
    expect(await screen.findByText("We could not load your access tokens.")).toBeInTheDocument();
  });

  it("looks again when the window gets focus, and says when that fails", async () => {
    show();
    await row("App a");
    api.list.mockResolvedValueOnce({ items: [app("a"), app("new")] });
    act(() => void window.dispatchEvent(new Event("focus")));
    await row("App new");
    api.list.mockRejectedValue(new Error("boom"));
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await within(section()).findByText("We could not check for changes, so this list may be out of date.")).toBeInTheDocument();
    expect(await row("App new")).toBeInTheDocument();
  });
});

describe("disconnecting", () => {
  const ask = async (name: string) => {
    show();
    await user.click(within(await row(name)).getByRole("button", { name: `Disconnect ${name}` }));
    return screen.findByRole("dialog", { name: `Disconnect ${name}?` });
  };

  it("says what happens, with scheduled posts for Full access only", async () => {
    const draft = await ask("App a");
    expect(draft).toHaveTextContent(
      "It loses access right away.Everything it made stays in PersonPress.Your connected platforms do not change.",
    );
    // Which of two rows with one name this is.
    expect(draft).toHaveTextContent("Sends you back to chatgpt.com. Connected 12 Dec 2026.");
    expect(draft).not.toHaveTextContent(/cannot be undone|already scheduled/);
    await user.click(within(draft).getByRole("button", { name: "Cancel" }));
    expect(api.disconnect).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Disconnect App a" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Disconnect App b" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent("Posts and articles already scheduled will still go out.");
  });

  it("asks for the list again, which can hold an app connected meanwhile", async () => {
    const dialog = await ask("App a");
    api.list.mockResolvedValue({ items: [app("new"), app("b")] });
    await user.click(within(dialog).getByRole("button", { name: "Disconnect app" }));
    expect(await row("App new")).toBeInTheDocument();
    expect(within(section()).queryByRole("heading", { name: "App a" })).toBeNull();
  });

  it("takes the row away, says so and moves focus to the heading", async () => {
    const dialog = await ask("App a");
    api.list.mockResolvedValue({ items: [app("b")] });
    await user.click(within(dialog).getByRole("button", { name: "Disconnect app" }));
    expect(await screen.findByText("App a disconnected.")).toBeInTheDocument();
    expect(api.disconnect).toHaveBeenCalledExactlyOnceWith("a");
    expect(within(section()).queryByRole("heading", { name: "App a" })).toBeNull();
    await waitFor(() => expect(heading()).toHaveFocus());
  });

  it.each([
    [new APIError("x", "RATE_LIMITED", 429), "App a was not disconnected. It still has access. Try again.", false],
    [new TypeError("Failed to fetch"), "We could not confirm that App a was disconnected. Try again.", false],
    [new APIError("x", "UNAUTHORIZED", 401), "Sign in again to disconnect this app.", true],
    [new APIError("x", "APP_NOT_FOUND", 404), "This app is not in the account that is signed in now.", true],
  ])("says in the dialog when it fails, case %#", async (error, message, signIn) => {
    api.disconnect.mockRejectedValue(error);
    const dialog = await ask("App a");
    await user.click(within(dialog).getByRole("button", { name: "Disconnect app" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(message);
    expect(screen.queryByText("App a disconnected.")).toBeNull();
    const link = within(dialog).queryByRole("link", { name: "Sign in again" });
    if (signIn) expect(link).toHaveAttribute("href", "/login?next=ai-agents");
    else expect(link).toBeNull();
  });

  it("does not carry a failure over to the next app", async () => {
    api.disconnect.mockRejectedValueOnce(new APIError("x", "RATE_LIMITED", 429));
    const dialog = await ask("App a");
    await user.click(within(dialog).getByRole("button", { name: "Disconnect app" }));
    await within(dialog).findByRole("alert");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Disconnect App b" }));
    expect(within(await screen.findByRole("dialog")).queryByRole("alert")).toBeNull();
  });

  it("removes an expired app without a dialog", async () => {
    api.list.mockResolvedValueOnce({ items: [app("old", { expired: true })] }).mockResolvedValue({ items: [] });
    show();
    const item = await row("App old");
    expect(item).toHaveTextContent("Expired");
    expect(item).toHaveTextContent("Connect again from the app.");
    expect(within(item).queryByRole("button", { name: /Disconnect/ })).toBeNull();
    await user.click(within(item).getByRole("button", { name: "Remove App old" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(await screen.findByText("App old removed.")).toBeInTheDocument();
    expect(heading()).toHaveFocus();
  });

  it("says when an expired app was not removed", async () => {
    api.list.mockResolvedValue({ items: [app("old", { expired: true })] });
    api.disconnect.mockRejectedValue(new Error("boom"));
    show();
    await user.click(within(await row("App old")).getByRole("button", { name: "Remove App old" }));
    expect(await screen.findByText("App old was not removed. Try again.")).toBeInTheDocument();
    expect(await row("App old")).toBeInTheDocument();
  });
});
