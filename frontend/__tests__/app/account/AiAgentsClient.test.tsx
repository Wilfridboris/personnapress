import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { ToastContainer } from "@/components/ui/Toast";
import { APIError } from "@/lib/api";
import type { AiAppId } from "@/lib/aiApps";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { AgentToken } from "@/lib/types";
import { AiAgentsClient } from "@/app/(app)/account/ai-agents/AiAgentsClient";
import { RESEND_REST_MS } from "@/components/agents/CreateTokenDialog";
import { expectNoSeriousViolations } from "../../a11y/axe";

const api = vi.hoisted(() => ({
  list: vi.fn(),
  apps: vi.fn(),
  create: vi.fn(),
  revoke: vi.fn(),
  plan: vi.fn(),
  me: vi.fn(),
  fetchAPI: vi.fn(),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  agentTokensApi: { list: api.list, create: api.create, revoke: api.revoke },
  connectedAppsApi: { list: api.apps },
  subscriptionsApi: { getMe: api.plan },
  accountApi: { getMe: api.me },
  fetchAPI: api.fetchAPI,
}));

const RAW = "ppa_RAWsecretRAWsecretRAWsecretRAWsecretRAWsecr";
const CURSOR = "Grok Build (Cursor)";
const DAY = 86_400_000;
const at = (days: number) => new Date(Date.now() + days * DAY).toISOString().replace("Z", "");

function token(id: string, overrides: Partial<AgentToken> = {}): AgentToken {
  return {
    id,
    name: `App ${id}`,
    token_prefix: "ppa_k3Jd",
    scope: "draft",
    expires_at: at(60),
    revoked_at: null,
    last_used_at: null,
    created_at: at(-10),
    ...overrides,
  };
}

/** True when the browser would ask before this page goes away. */
function asksBeforeLeaving(): boolean {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

let queryClient: QueryClient;
let user: ReturnType<typeof userEvent.setup>;
const writeText = vi.fn<(text: string) => Promise<void>>();

async function renderPage(tokens: AgentToken[] = [], initialApp: AiAppId | null = null) {
  api.list.mockResolvedValue({ items: tokens });
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <main>
        <AiAgentsClient initialApp={initialApp} />
      </main>
      <ToastContainer />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.queryByText("Loading Access tokens")).toBeNull());
  return view;
}

const dialog = (name: string) => screen.findByRole("dialog", { name });
const button = (name: string | RegExp) => screen.getByRole("button", { name });

/** The alert holding this text; the toast region is an alert too, always mounted. */
async function alertWith(text: string) {
  const alert = (await screen.findByText(text)).closest('[role="alert"]');
  expect(alert).not.toBeNull();
}

async function openForm() {
  await user.click(button("New token"));
  return dialog("New access token");
}

async function createToken(name = "Cursor") {
  await openForm();
  if (name) await user.type(screen.getByLabelText("Name"), name);
  await user.click(button("Create token"));
}

beforeEach(() => {
  vi.resetAllMocks();
  user = userEvent.setup();
  writeText.mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  api.create.mockResolvedValue({ ...token("new", { name: "Cursor" }), token: RAW });
  api.revoke.mockResolvedValue(undefined);
  api.apps.mockResolvedValue({ items: [] });
  api.plan.mockResolvedValue({ status: "active" });
  api.me.mockResolvedValue({ email: "owner@example.com", has_password: true });
  api.fetchAPI.mockResolvedValue({});
  useUIStore.setState({ toasts: [] });
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  vi.useRealTimers();
  onlineManager.setOnline(true);
  window.localStorage.clear();
});

describe("the page", () => {
  it("has the headings in order, the way back, and what no agent can do", async () => {
    const { container } = await renderPage();
    expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "AI agents",
      "What agents can do",
      "Draft only",
      "Full access also",
      "No agent can",
      "Connect an AI app",
      "Connected apps",
      "Access tokens",
    ]);
    expect(screen.getByRole("link", { name: "Back to Account" })).toHaveAttribute("href", "/account");
    expect(screen.getByText(/No access tokens yet\./)).toBeInTheDocument();
    expect(container).toHaveTextContent("Changing your password keeps your AI apps connected. Resetting it ends their access.");
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("loads and fails on its own, with a retry", async () => {
    api.list.mockRejectedValueOnce(new Error("boom"));
    queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <AiAgentsClient initialApp={null} />
      </QueryClientProvider>,
    );
    expect(screen.getByText("Loading Access tokens")).toBeInTheDocument();
    await alertWith("We could not load your access tokens.");
    expect(button("New token")).toBeEnabled();
    api.list.mockResolvedValue({ items: [token("a")] });
    await user.click(button("Try again"));
    expect(await screen.findByRole("heading", { name: "App a" })).toBeInTheDocument();
  });

  it.each([
    ["trial_expired", "until you choose a plan."],
    ["canceled", "until you choose a plan."],
    ["past_due", "until your payment goes through."],
  ])("says what a %s plan means and still lets people create tokens", async (status, ending) => {
    api.plan.mockResolvedValue({ status });
    await renderPage();
    expect(await screen.findByText(new RegExp(ending))).toBeInTheDocument();
    expect(button("New token")).not.toHaveAttribute("aria-disabled");
  });

  it.each(["active", "trialing"])("says nothing about a plan that is %s", async (status) => {
    api.plan.mockResolvedValue({ status });
    await renderPage();
    await waitFor(() => expect(queryClient.getQueryData(["subscription"])).toEqual({ status }));
    expect(screen.queryByText(/Agents can read your content/)).toBeNull();
  });

  it("says nothing about a plan that has not loaded", async () => {
    api.plan.mockReturnValue(new Promise(() => {}));
    await renderPage();
    expect(api.plan).toHaveBeenCalled();
    expect(screen.queryByText(/Agents can read your content/)).toBeNull();
  });

  it("says when a later check failed, and keeps the list it has", async () => {
    await renderPage([token("a")]);
    api.list.mockRejectedValue(new Error("boom"));
    act(() => void window.dispatchEvent(new Event("focus")));
    await alertWith("We could not check for changes, so this list may be out of date.");
    expect(screen.getByRole("heading", { name: "App a" })).toBeInTheDocument();
    api.list.mockResolvedValue({ items: [token("a"), token("b")] });
    await user.click(button("Try again"));
    expect(await screen.findByRole("heading", { name: "App b" })).toBeInTheDocument();
    expect(screen.queryByText(/may be out of date/)).toBeNull();
  });

  it("fails visibly while offline", async () => {
    onlineManager.setOnline(false);
    api.list.mockRejectedValue(new TypeError("Failed to fetch"));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AiAgentsClient initialApp={null} />
      </QueryClientProvider>,
    );
    await alertWith("We could not load your access tokens.");
  });
});

describe("connecting an app", () => {
  it("links to the public setup guide", async () => {
    await renderPage();
    const section = screen.getByRole("region", { name: "Connect an AI app" });
    const link = within(section).getByRole("link", { name: "setup guide (opens in a new tab)" });
    expect(link).toHaveAttribute("href", "/mcp-server/docs");
    // In this tab it would leave the page, and lose a token that is shown once.
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("starts with nothing chosen and offers every app", async () => {
    await renderPage();
    const group = screen.getByRole("radiogroup", { name: "Which AI app do you use?" });
    const options = within(group).getAllByRole("radio");
    expect(options.map((o) => o.textContent)).toEqual(["Claude", "ChatGPT", "Claude Code", CURSOR, "Another app"]);
    for (const option of options) expect(option).not.toBeChecked();
    expect(screen.queryByText(/not available yet/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Create access token" })).toBeNull();
  });

  it("2h: opens with the steps ?app= names", async () => {
    const { container } = await renderPage([], "cursor");
    const steps = screen.getByRole("list", { name: `Steps for ${CURSOR}` });
    expect(within(steps).getAllByRole("listitem")).toHaveLength(5);
    expect(steps).toHaveTextContent("select Allow.");
    // Signing in takes no token: neither the snippet nor a button for one.
    expect(steps).not.toHaveTextContent(/Bearer|YOUR_TOKEN/);
    expect(screen.queryByRole("button", { name: "Create access token" })).toBeNull();
    expect(container).toHaveTextContent("You do not need an access token for this app.");
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("chooses by keyboard, keeps focus and announces the steps", async () => {
    await renderPage();
    const first = screen.getByRole("radio", { name: "Claude Code" });
    act(() => first.focus());
    await user.keyboard("{ArrowRight}");
    expect(screen.queryByRole("list", { name: /Steps for/ })).toBeNull();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("radio", { name: CURSOR })).toHaveFocus();
    expect(screen.getByText(`Steps for ${CURSOR}`)).toHaveAttribute("role", "status");
  });

  it("gives another app everything its settings can ask for, and a way to check", async () => {
    await renderPage([], "other");
    for (const name of ["Copy server URL", "Copy authorization header", "Copy header value"]) {
      expect(button(name)).toBeInTheDocument();
    }
    expect(screen.getByText(/The header name is Authorization/)).toBeInTheDocument();
    expect(screen.getByText(/^Ask your app to list your PersonPress Clients\./)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Create access token" })).toHaveLength(1);
  });

  it("says how to replace an entry an app already has", async () => {
    await renderPage([], "claude-code");
    expect(screen.getByRole("figure", { name: "Command to remove an old entry" })).toHaveTextContent(
      "claude mcp remove personpress --scope user",
    );
    await user.click(screen.getByRole("radio", { name: CURSOR }));
    expect(screen.getByText(/If personpress is already there, put this in its place\./)).toBeInTheDocument();
  });

  it("shows another app's new token with the server URL and both forms of the header", async () => {
    await renderPage([], "other");
    await user.click(button("Create access token"));
    await user.type(screen.getByLabelText("Name"), "My app");
    await user.click(button("Create token"));
    const reveal = await dialog("Copy your token now");
    const value = (name: string) => within(reveal).getByRole("figure", { name }).querySelector("code")!.textContent;
    expect(value("Server URL")).toMatch(/\/mcp$/);
    expect(value("Authorization header")).toBe(`Authorization: Bearer ${RAW}`);
    expect(value("Header value")).toBe(`Bearer ${RAW}`);

    // The address alone does not save the token.
    await user.click(within(reveal).getByRole("button", { name: "Copy server URL" }));
    expect(asksBeforeLeaving()).toBe(true);
    await user.click(button("Done"));
    expect(await dialog("Close without copying the token?")).toBeInTheDocument();
  });

  it("goes back to the app's own button after a token was copied", async () => {
    await renderPage([], "other");
    await user.click(button("Create access token"));
    expect(screen.getByLabelText("Name")).toHaveValue("");
    await user.type(screen.getByLabelText("Name"), "My app");
    await user.click(button("Create token"));
    await dialog("Copy your token now");
    await user.click(button("Copy access token"));
    await user.click(button("Done"));
    expect(button("Create access token")).toHaveFocus();
  });
});

describe("creating a token", () => {
  it("2a: an unchanged form sends draft and 90 days, and every open starts there", async () => {
    await renderPage();
    await openForm();
    expect(screen.getByLabelText("Name")).toHaveFocus();
    await user.click(screen.getByRole("radio", { name: "Full access" }));
    await user.click(screen.getByRole("radio", { name: "No expiry" }));
    expect(screen.getByText("Works until you revoke it.")).toBeInTheDocument();
    await user.click(button("Cancel"));
    expect(button("New token")).toHaveFocus();

    await openForm();
    expect(screen.getByRole("radio", { name: "Draft only" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "90 days" })).toBeChecked();
    await user.type(screen.getByLabelText("Name"), "  Cursor {Enter}");
    expect(api.create).toHaveBeenCalledExactlyOnceWith({ name: "Cursor", scope: "draft", expires_in_days: 90 });
  });

  it.each([
    ["Draft only", "30 days", "draft", 30],
    ["Full access", "90 days", "full", 90],
    ["Full access", "1 year", "full", 365],
    ["Draft only", "No expiry", "draft", null],
    ["Full access", "No expiry", "full", null],
  ])("2a: %s for %s sends exactly that", async (level, lifetime, scope, days) => {
    await renderPage();
    await openForm();
    await user.type(screen.getByLabelText("Name"), "Cursor");
    await user.click(screen.getByRole("radio", { name: level }));
    await user.click(screen.getByRole("radio", { name: lifetime }));
    await user.click(button("Create token"));
    expect(api.create).toHaveBeenCalledExactlyOnceWith({ name: "Cursor", scope, expires_in_days: days });
  });

  it("2b: warns while Full access is chosen", async () => {
    await renderPage();
    const form = await openForm();
    const warning = "This agent can publish without you checking first";
    expect(within(form).queryByText(warning)).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Full access" }));
    expect(within(form).getByText(warning)).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
    await user.click(screen.getByRole("radio", { name: "Draft only" }));
    expect(within(form).queryByText(warning)).toBeNull();
  }, 20_000);

  it("asks for a name and goes back to it", async () => {
    await renderPage();
    await createToken("   ");
    const name = screen.getByLabelText("Name");
    expect(name).toHaveFocus();
    expect(name).toHaveAccessibleDescription(/Enter a name for this token\./);
    expect(api.create).not.toHaveBeenCalled();
  });

  it("cannot be closed or sent twice while creating", async () => {
    let finish!: (value: unknown) => void;
    api.create.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await renderPage();
    await createToken();
    await user.click(button("Creating"));
    await user.keyboard("{Escape}");
    expect(asksBeforeLeaving()).toBe(true);
    expect(await dialog("New access token")).toBeInTheDocument();
    expect(api.create).toHaveBeenCalledTimes(1);
    await act(async () => finish({ ...token("new"), token: RAW }));
    expect(await dialog("Copy your token now")).toBeInTheDocument();
  });

  it.each([
    [new APIError("x", "TOKEN_LIMIT_REACHED", 409), "You already have 20 active tokens. Revoke one, then create a new one.", 2],
    [new APIError("x", "RATE_LIMITED", 429), "Too many attempts. Wait a minute and try again.", 1],
    [new TypeError("Failed to fetch"), "We could not confirm that the token was created. Check the list and revoke any token you did not copy.", 2],
    [new APIError("x", "UNKNOWN_ERROR", 500), "We could not confirm that the token was created. Check the list and revoke any token you did not copy.", 2],
    [new APIError("x", "UNKNOWN_ERROR", 422), "The token was not created. Try again.", 1],
  ])("keeps the entries after a refusal, case %#", async (err, message, listCalls) => {
    api.create.mockRejectedValue(err);
    await renderPage();
    await openForm();
    await user.type(screen.getByLabelText("Name"), "Cursor");
    await user.click(screen.getByRole("radio", { name: "Full access" }));
    await user.click(screen.getByRole("radio", { name: "30 days" }));
    await user.click(button("Create token"));
    await alertWith(message);
    expect(screen.getByLabelText("Name")).toHaveValue("Cursor");
    expect(screen.getByRole("radio", { name: "Full access" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "30 days" })).toBeChecked();
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(listCalls));
  });

  it("asks for a new sign-in after a password reset, with a way back here", async () => {
    api.create.mockRejectedValue(new APIError("x", "SIGN_IN_AGAIN", 403));
    await renderPage();
    await createToken();
    await alertWith("Sign in again to create a token.");
    expect(screen.getByText("You will need to fill in this form again.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute("href", "/login?next=ai-agents");
    expect(screen.getByLabelText("Name")).toHaveValue("Cursor");
  });

  it("comes back to the app whose steps were open", async () => {
    api.create.mockRejectedValue(new APIError("x", "SIGN_IN_AGAIN", 403));
    await renderPage();
    await user.click(screen.getByRole("radio", { name: "Another app" }));
    await user.click(button("Create access token"));
    await user.type(screen.getByLabelText("Name"), "My app");
    await user.click(button("Create token"));
    await alertWith("Sign in again to create a token.");
    expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute("href", "/login?next=ai-agents-other");
  });

  it("brings every failure into view, also the same one twice", async () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled(this.textContent);
    };
    api.create.mockRejectedValue(new APIError("x", "RATE_LIMITED", 429));
    await renderPage();
    await createToken();
    await alertWith("Too many attempts. Wait a minute and try again.");
    const first = screen.getByText(/Too many attempts/);
    await user.click(button("Create token"));
    // A new alert element, so a screen reader reads it again.
    await waitFor(() => expect(first).not.toBeInTheDocument());
    await alertWith("Too many attempts. Wait a minute and try again.");
    expect(scrolled.mock.calls).toEqual([
      ["Too many attempts. Wait a minute and try again."],
      ["Too many attempts. Wait a minute and try again."],
    ]);
  });

  it("lets the email be sent again after a while, and names a limit", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    api.create.mockRejectedValue(new APIError("x", "EMAIL_NOT_VERIFIED", 403));
    await renderPage();
    await createToken();
    api.fetchAPI.mockRejectedValueOnce(new APIError("x", "RATE_LIMIT_EXCEEDED", 429));
    await user.click(await screen.findByRole("button", { name: "Resend email" }));
    expect(await screen.findByText("Too many attempts. Wait a minute and try again.")).toBeInTheDocument();
    await user.click(button("Resend email"));
    await screen.findByText("Sent. It can take a minute to arrive.");
    expect(button("Resend email")).toHaveAttribute("aria-disabled", "true");
    act(() => void vi.advanceTimersByTime(RESEND_REST_MS));
    expect(button("Resend email")).not.toHaveAttribute("aria-disabled");
    expect(button("Resend email")).toHaveFocus();
    await user.click(button("Resend email"));
    expect(api.fetchAPI).toHaveBeenCalledTimes(3);
  });

  it("offers a new verification email", async () => {
    api.create.mockRejectedValue(new APIError("x", "EMAIL_NOT_VERIFIED", 403));
    await renderPage();
    await createToken();
    await alertWith("Verify your email before you create a token.");
    api.fetchAPI.mockRejectedValueOnce(new Error("boom"));
    await user.click(button("Resend email"));
    expect(await screen.findByText("The email was not sent. Try again.")).toBeInTheDocument();
    await user.click(button("Resend email"));
    expect(await screen.findByText("Sent. It can take a minute to arrive.")).toBeInTheDocument();
    expect(button("Resend email")).toHaveFocus();
    // Resending never sends the form again.
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(api.fetchAPI).toHaveBeenLastCalledWith("/auth/resend-verification", {
      method: "POST",
      body: JSON.stringify({ email: "owner@example.com" }),
    });
  });
});

describe("seeing the token once", () => {
  it("2c: leaves the token nowhere after closing", async () => {
    await renderPage();
    await createToken();
    const reveal = await dialog("Copy your token now");
    expect(reveal).toHaveTextContent(RAW);
    expect(button("Copy access token")).toHaveFocus();
    await expectNoSeriousViolations(document.body);
    await user.click(button("Copy access token"));
    expect(writeText).toHaveBeenCalledWith(RAW);
    await user.click(button("Done"));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.documentElement.outerHTML).not.toContain(RAW);
    const cached = [
      ...queryClient.getQueryCache().getAll().map((q) => q.state),
      ...queryClient.getMutationCache().getAll().map((m) => m.state),
    ];
    expect(JSON.stringify(cached)).not.toContain(RAW);
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toContain(RAW);
    expect(JSON.stringify(useUIStore.getState())).not.toContain(RAW);
    expect(window.location.href).not.toContain(RAW);

    expect(screen.getByText("Token created.")).toBeInTheDocument();
    expect(button("New token")).toHaveFocus();
    expect(api.list).toHaveBeenCalledTimes(2);
  }, 20_000);

  it("2d: asks before closing without a copy, and can go back", async () => {
    await renderPage();
    await createToken();
    await dialog("Copy your token now");
    await user.keyboard("{Escape}");
    const confirm = await dialog("Close without copying the token?");
    expect(confirm).toHaveTextContent("You will not be able to see this token again.");
    expect(confirm).toHaveTextContent("It stays active and counts toward your 20 tokens until you revoke it.");
    expect(button("Back to the token")).toHaveFocus();
    await user.click(button("Back to the token"));
    expect(await dialog("Copy your token now")).toHaveTextContent(RAW);
    await user.click(button("Done"));
    await user.click(button("Close anyway"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.textContent).not.toContain(RAW);
    expect(button("New token")).toHaveFocus();
    expect(screen.queryByText("Token created.")).toBeNull();
  });

  it("warns before a reload or Back until the token was copied", async () => {
    await renderPage();
    expect(asksBeforeLeaving()).toBe(false);
    await createToken();
    await dialog("Copy your token now");
    expect(asksBeforeLeaving()).toBe(true);

    act(() => window.history.back());
    await dialog("Close without copying the token?");
    await user.click(button("Back to the token"));
    // The guard is up again.
    act(() => window.history.back());
    await dialog("Close without copying the token?");
    await user.click(button("Back to the token"));

    await user.click(button("Copy access token"));
    expect(asksBeforeLeaving()).toBe(false);
    // Its extra history entry goes away on its own.
    await waitFor(() => expect(window.history.state?.ppLeaveGuard).toBeUndefined());
    expect(screen.queryByRole("dialog", { name: "Close without copying the token?" })).toBeNull();
  });

  it("2d: copying either block counts", async () => {
    await renderPage();
    await createToken();
    await dialog("Copy your token now");
    await user.click(button("Copy authorization header"));
    expect(writeText).toHaveBeenCalledWith(`Authorization: Bearer ${RAW}`);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("the token list", () => {
  const twenty = Array.from({ length: 20 }, (_, i) => token(`t${i}`));
  const LIMIT = "You have 20 active tokens, the most allowed. Revoke one first.";

  it("2e: blocks both create buttons at 20 active tokens, and says why", async () => {
    await renderPage(twenty, "other");
    for (const name of ["New token", "Create access token"]) {
      const el = button(name);
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAccessibleDescription(LIMIT);
      el.focus();
      expect(el).toHaveFocus();
      await user.click(el);
      expect(screen.queryByRole("dialog")).toBeNull();
    }
  });

  it("2e: revoked and expired tokens do not count", async () => {
    await renderPage([
      ...twenty.slice(1),
      token("revoked", { revoked_at: at(-1) }),
      token("expired", { expires_at: at(-1) }),
    ]);
    expect(button("New token")).not.toHaveAttribute("aria-disabled");
  });

  it("2f: a token that expired yesterday stays, with a replacement that starts from Draft only", async () => {
    await renderPage([token("old", { name: "Cursor on my laptop", scope: "full", expires_at: at(-1) })]);
    const row = within(screen.getByRole("list", { name: "Access tokens" })).getByRole("listitem");
    expect(row).toHaveTextContent("Full access");
    expect(row).toHaveTextContent("Expired");
    expect(row).toHaveTextContent("This app can no longer reach PersonPress.");
    expect(within(row).queryByRole("button", { name: /^Revoke/ })).toBeNull();
    await user.click(within(row).getByRole("button", { name: /^Create a replacement/ }));
    expect(screen.getByLabelText("Name")).toHaveValue("Cursor on my laptop");
    expect(screen.getByRole("radio", { name: "Draft only" })).toBeChecked();
    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(
      "The old token had Full access. This one starts as Draft only.",
    );
    await user.click(button("Cancel"));
    expect(button(/^Create a replacement/)).toHaveFocus();
  });

  it("a replacement comes with the server URL and the header, and no note when nothing changes", async () => {
    await renderPage([token("old", { expires_at: at(-1) })]);
    await user.click(button("Create a replacement for App old"));
    expect(screen.queryByText(/The old token had/)).toBeNull();
    await user.click(button("Create token"));
    const reveal = await dialog("Copy your token now");
    expect(within(reveal).getByRole("figure", { name: "Server URL" })).toBeInTheDocument();
    expect(within(reveal).getByRole("figure", { name: "Authorization header" })).toHaveTextContent(RAW);
  });

  it("notices a token that expires while the page is open, and lifts the limit", async () => {
    const list = [...twenty.slice(1), token("short", { expires_at: new Date(Date.now() + 1500).toISOString() })];
    await renderPage(list);
    expect(button("New token")).toHaveAttribute("aria-disabled", "true");
    expect(button("Revoke App short")).toBeInTheDocument();
    expect(await screen.findByText("This app can no longer reach PersonPress.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke App short" })).toBeNull();
    expect(button("New token")).not.toHaveAttribute("aria-disabled");
    // By the clock, without asking the server.
    expect(api.list).toHaveBeenCalledTimes(1);
  });

  it("shows a first use when the window gets focus again", async () => {
    await renderPage([token("a")]);
    expect(screen.getByRole("list", { name: "Access tokens" })).toHaveTextContent("Not used yet");
    api.list.mockResolvedValue({ items: [token("a", { last_used_at: new Date().toISOString() })] });
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await screen.findByText(/Last used today/)).toBeInTheDocument();
  });

  it("says when each token ends", async () => {
    await renderPage([
      token("dated", { expires_at: "2099-03-24T12:00:00" }),
      token("open", { expires_at: null }),
      token("over", { expires_at: "2020-03-24T12:00:00" }),
    ]);
    const [dated, open] = within(screen.getByRole("list", { name: "Access tokens" })).getAllByRole("listitem");
    expect(dated).toHaveTextContent("Expires 24 Mar 2099");
    expect(open).toHaveTextContent("No expiry");
    await user.click(button("Past tokens (1)"));
    expect(screen.getByRole("list", { name: "Past tokens" })).toHaveTextContent("Expired 24 Mar 2020");
  });

  it("keeps revoked and long expired tokens under Past tokens", async () => {
    const { container } = await renderPage([
      token("soon", { expires_at: at(3), last_used_at: new Date().toISOString() }),
      token("gone", { revoked_at: "2026-12-12T12:00:00" }),
      token("ancient", { expires_at: at(-40) }),
    ]);
    const list = screen.getByRole("list", { name: "Access tokens" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(list).toHaveTextContent("Expires soon");
    expect(list).toHaveTextContent("Last used today");
    await user.click(button("Past tokens (2)"));
    const past = screen.getByRole("list", { name: "Past tokens" });
    expect(past).toHaveTextContent("Revoked 12 Dec 2026");
    expect(within(past).queryByRole("button", { name: /^Revoke/ })).toBeNull();
    await expectNoSeriousViolations(container);
  }, 20_000);
});

describe("revoking", () => {
  const SCHEDULED = /Posts and articles already scheduled will still go out\./;

  it("2g: names scheduled posts for Full access only", async () => {
    await renderPage([token("a"), token("b", { scope: "full" })]);
    await user.click(button("Revoke App a"));
    let confirm = await dialog("Revoke App a?");
    expect(confirm).not.toHaveTextContent(SCHEDULED);
    expect(confirm).toHaveTextContent("This token starts with ppa_k3Jd.");
    expect(button("Cancel")).toHaveFocus();
    await user.click(button("Cancel"));
    expect(button("Revoke App a")).toHaveFocus();
    await user.click(button("Revoke App b"));
    confirm = await dialog("Revoke App b?");
    expect(confirm).toHaveTextContent(SCHEDULED);
    expect(confirm).toHaveTextContent("This cannot be undone.");
  });

  it.each([
    ["revoked", undefined],
    ["already gone", new APIError("x", "TOKEN_NOT_FOUND", 404)],
  ])("treats %s as done and moves focus to New token", async (_name, err) => {
    if (err) api.revoke.mockRejectedValue(err);
    await renderPage([token("a"), token("b")]);
    api.list.mockResolvedValue({ items: [token("a", { revoked_at: at(-1) }), token("b")] });
    await user.click(button("Revoke App a"));
    await user.click(button("Revoke token"));
    expect(await screen.findByText("Token revoked.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(button("New token")).toHaveFocus();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Revoke App a" })).toBeNull());
    expect(api.list.mock.calls.length).toBeGreaterThan(1);
  });

  async function revokeA() {
    await user.click(button("Revoke App a"));
    await user.click(button("Revoke token"));
  }

  it.each([
    ["pending", () => new Promise(() => {})],
    ["failed", () => Promise.reject(new Error("boom"))],
  ])("moves the row to Past tokens while the next list is %s", async (_name, next) => {
    await renderPage([token("a"), token("b")]);
    api.list.mockImplementation(next);
    await revokeA();
    await user.click(await screen.findByRole("button", { name: "Past tokens (1)" }));
    expect(screen.getByRole("list", { name: "Past tokens" })).toHaveTextContent("App a");
    expect(screen.queryByRole("button", { name: "Revoke App a" })).toBeNull();
  });

  const UNCONFIRMED = "We could not confirm that the token was revoked. Check the list, then try again.";

  it.each([
    ["no answer", new TypeError("Failed to fetch")],
    ["an unreadable answer", new APIError("x", "NETWORK_ERROR")],
    ["a server error", new APIError("x", "UNKNOWN_ERROR", 500)],
    ["not found while the list still has it", new APIError("x", "TOKEN_NOT_FOUND", 404)],
  ])("does not claim anything after %s, and asks the list", async (_name, err) => {
    api.revoke.mockRejectedValue(err);
    await renderPage([token("a")]);
    await revokeA();
    await alertWith(UNCONFIRMED);
    expect(screen.queryByText(/It still works/)).toBeNull();
    expect(screen.queryByText("Token revoked.")).toBeNull();
    expect(api.list).toHaveBeenCalledTimes(2);
  });

  it("says so when the list proves that a revoke without an answer worked", async () => {
    api.revoke.mockRejectedValue(new TypeError("Failed to fetch"));
    await renderPage([token("a")]);
    api.list.mockResolvedValue({ items: [token("a", { revoked_at: at(0) })] });
    await revokeA();
    expect(await screen.findByText("Token revoked.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("does not call a token revoked that belongs to another account", async () => {
    // The server keeps revoked tokens in the list, so a missing one was never this account's.
    api.revoke.mockRejectedValue(new APIError("x", "TOKEN_NOT_FOUND", 404));
    await renderPage([token("a")]);
    api.list.mockResolvedValue({ items: [token("z")] });
    await revokeA();
    await alertWith(
      "This token is not in the account that is signed in now. Sign in to the account that has it, then revoke it.",
    );
    expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute("href", "/login?next=ai-agents");
    expect(screen.queryByText("Token revoked.")).toBeNull();
  });

  it("asks for a new sign-in when the session ended", async () => {
    api.revoke.mockRejectedValue(new APIError("x", "INVALID_TOKEN", 401));
    await renderPage([token("a")]);
    await revokeA();
    await alertWith("Sign in again to revoke this token.");
    expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute("href", "/login?next=ai-agents");
  });

  it("fails visibly while offline", async () => {
    await renderPage([token("a")]);
    onlineManager.setOnline(false);
    api.revoke.mockRejectedValue(new TypeError("Failed to fetch"));
    api.list.mockRejectedValue(new TypeError("Failed to fetch"));
    await revokeA();
    await alertWith(UNCONFIRMED);
  });

  it("keeps focus on New token when a revoke lifts the limit", async () => {
    const twenty = Array.from({ length: 20 }, (_, i) => token(`t${i}`));
    await renderPage(twenty);
    api.list.mockResolvedValue({ items: twenty.slice(1) });
    await user.click(button("Revoke App t0"));
    await user.click(button("Revoke token"));
    await waitFor(() => expect(button("New token")).not.toHaveAttribute("aria-disabled"));
    expect(button("New token")).toHaveFocus();
  });

  it("says so in the dialog when it fails", async () => {
    api.revoke.mockRejectedValue(new APIError("x", "FORBIDDEN", 403));
    await renderPage([token("a")]);
    await user.click(button("Revoke App a"));
    await user.click(button("Revoke token"));
    await alertWith("The token was not revoked. It still works. Try again.");
    await user.click(button("Cancel"));
    await user.click(button("Revoke App a"));
    expect(screen.queryByText(/It still works/)).toBeNull();
  });
});
