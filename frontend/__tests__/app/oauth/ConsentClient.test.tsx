import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ASK_MS, ConsentClient, SETTLE_MS } from "@/app/oauth/consent/ConsentClient";
import ConsentPage, { metadata } from "@/app/oauth/consent/page";
import { APP_READS_LINE, FULL_WARNING, NEVER_LINE, PLAN_USE_LINE } from "@/lib/aiAgents";
import { APIError } from "@/lib/api";
import * as consent from "@/lib/consent";
import type { ConsentReady, ConsentRequest } from "@/lib/consent";
import { expectNoSeriousViolations } from "../../a11y/axe";

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => nav,
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));
const api = vi.hoisted(() => ({ fetchAPI: vi.fn(), plan: vi.fn(), go: vi.fn() }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  fetchAPI: api.fetchAPI,
  subscriptionsApi: { getMe: api.plan },
}));
vi.mock("@/lib/consent", async (original) => ({
  ...(await original<typeof import("@/lib/consent")>()),
  goTo: api.go,
}));

const READY: ConsentReady = {
  state: "ready",
  request_id: "r1",
  app_name: "ChatGPT",
  redirect: { kind: "web", host: "chatgpt.com" },
  email: "sarah@acme.com",
};
const BACK = "https://chatgpt.com/cb?code=c&state=s";
/** After Allow, until the app has used its code (test_a_request_is_answered_once in backend/tests/mcp). */
const UNUSED: ConsentRequest = { state: "expired", request_id: "r1" };

/** This site's own routes, as the page calls them. */
const server = vi.fn<(path: string, init?: RequestInit) => Promise<Response>>();
let asked: ConsentRequest;
let decide: () => Promise<Response>;
const posts = () => server.mock.calls.filter(([, init]) => init?.method === "POST").map(([path, init]) => [path, JSON.parse(init!.body as string)]);

let user: ReturnType<typeof userEvent.setup>;
let clock: number;

beforeEach(() => {
  vi.resetAllMocks();
  user = userEvent.setup();
  clock = 1_800_000_000_000;
  vi.spyOn(Date, "now").mockImplementation(() => clock);
  asked = READY;
  decide = async () => Response.json({ redirect_to: BACK });
  // Answers only the calls this site has routes for (routes.test.ts).
  server.mockImplementation(async (path, init) => {
    const call = `${init?.method ?? "GET"} ${path}`;
    if (call === "GET /oauth/request") return Response.json(asked);
    if (call === "POST /oauth/allow" || call === "POST /oauth/cancel") return decide();
    return Response.json({}, { status: 404 });
  });
  vi.stubGlobal("fetch", server);
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  api.plan.mockResolvedValue({ status: "active" });
  api.fetchAPI.mockResolvedValue({});
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function open(request: ConsentRequest = READY, { settle = true } = {}) {
  asked = request;
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <main>
        <ConsentClient />
      </main>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(server).toHaveBeenCalled());
  if (request.state === "ready") await screen.findByRole("radiogroup");
  if (settle) clock += SETTLE_MS;
  return view;
}

const title = (name: string | RegExp) => screen.findByRole("heading", { level: 1, name });
const button = (name: string) => screen.getByRole("button", { name });
const refusal = (code: string, status: number) => async () => Response.json({ detail: { error: { code, message: "x" } } }, { status });

describe("the question", () => {
  it("says which app, where it leads, which account and what it reaches", async () => {
    const { container } = await open();
    expect(await title('Let "ChatGPT" use PersonPress?')).toBeInTheDocument();
    const facts = [...container.querySelectorAll("dl > div")].map((row) => [
      row.querySelector("dt")!.textContent,
      row.querySelector("dd")!.textContent,
    ]);
    expect(facts).toEqual([
      ["Sends you back to", "chatgpt.com"],
      ["Your account", "sarah@acme.comUse another account"],
      ["Access", "Every Client"],
    ]);
    expect(container).toHaveTextContent(
      "PersonPress has not checked this appIts name is what the app calls itself. Continue only if you just started this yourself and chatgpt.com is the address you expect.",
    );
    expect(container).toHaveTextContent(`${NEVER_LINE}${APP_READS_LINE} ${PLAN_USE_LINE}`);
    expect(container).toHaveTextContent("You can stop this at any time in Account, AI agents.");
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("reads the notice before the choice, and gives nothing focus", async () => {
    const { container } = await open();
    await title(/ChatGPT/);
    const order = [...container.querySelectorAll("h1, dl, [role=radiogroup], button")].map((el) => el.tagName + (el.textContent ?? "").slice(0, 5));
    expect(order.at(-2)).toBe("BUTTONAllow");
    const notice = screen.getByText("PersonPress has not checked this app");
    expect(notice.compareDocumentPosition(screen.getByRole("radiogroup")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(notice.closest('[role="alert"], [role="status"]')).toBeNull();
    expect(document.body).toHaveFocus();
  });

  it.each([
    [{ kind: "computer", host: "localhost:41234" }, "An app on this computer"],
    [{ kind: "app", host: "cursor" }, "An app on this device (cursor)"],
    [{ kind: "app", host: "cursor", path: "anysphere.cursor-mcp/oauth/callback" }, "An app on this device (cursor)"],
  ] as const)("names a place that is no website: %j", async (redirect, shown) => {
    const { container } = await open({ ...READY, redirect });
    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(container).toHaveTextContent("Continue only if you just started this yourself from an app on this device.");
    expect(container).not.toHaveTextContent("is the address you expect");
    // Where in the app, when it said so.
    expect(container.querySelector("dd")!.textContent).toBe(shown + ("path" in redirect ? redirect.path : ""));
  });

  it("4b, 4c: shows a long address whole, and a name with markup as text", async () => {
    const host = `${"a".repeat(50)}.example.com`;
    const { container } = await open({ ...READY, app_name: "<b>PersonPress</b>", redirect: { kind: "web", host } });
    expect(await title('Let "<b>PersonPress</b>" use PersonPress?')).toBeInTheDocument();
    expect(container.querySelector("b")).toBeNull();
    const shown = container.querySelector("dd")!;
    expect(shown).toHaveTextContent(host);
    expect(shown.className).toMatch(/overflow-wrap:anywhere/);
    expect(shown.className).not.toMatch(/truncate|line-clamp/);
  });

  it("has a title for an app without a name", async () => {
    await open({ ...READY, app_name: null });
    expect(await title("Let an AI app use PersonPress?")).toBeInTheDocument();
  });

  it.each([
    ["trial_expired", /until you choose a plan\./],
    ["past_due", /until your payment goes through\./],
  ])("says what a %s plan means before the choice, and still allows", async (status, line) => {
    api.plan.mockResolvedValue({ status });
    await open();
    const said = await screen.findByText(line);
    expect(said.compareDocumentPosition(screen.getByRole("radiogroup")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await user.click(button("Allow"));
    expect(posts()).toHaveLength(1);
  });

  it("takes nothing from the page's address", async () => {
    window.history.replaceState(null, "", "/oauth/consent?name=Evil&redirect=https://evil.example&level=full&next=https://evil.example");
    const { container } = await open();
    await title(/ChatGPT/);
    expect(container.innerHTML).not.toMatch(/evil/i);
    expect(screen.getByRole("radio", { name: /Draft only/ })).toBeChecked();
    window.history.replaceState(null, "", "/");
  });
});

describe("Allow", () => {
  it("4a: sends Draft only unless the person changed it, and leaves for the app", async () => {
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    expect(posts()).toEqual([["/oauth/allow", { request_id: "r1", email: "sarah@acme.com", level: "draft" }]]);
    expect(await title("You are connected")).toHaveFocus();
    expect(api.go).toHaveBeenCalledExactlyOnceWith(BACK);
    expect(button("Continue to chatgpt.com")).toBeInTheDocument();
    expect(screen.getByText("Go back to the app to continue. You can close this tab.")).toBeInTheDocument();
    // The address holds the code, so it is nowhere in the page.
    expect(document.documentElement.outerHTML).not.toContain("code=c");
  });

  it("goes back to the app once more by hand, and then forgets the address", async () => {
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    await title("You are connected");
    const link = button("Continue to chatgpt.com");
    asked = UNUSED;
    act(() => {
      link.click();
    });
    link.click();
    await waitFor(() => expect(api.go.mock.calls).toEqual([[BACK], [BACK]]));
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(/If the app is still waiting, connect again from the app\./)).toBeInTheDocument();
  });

  const connected = async () => {
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    await title("You are connected");
    api.go.mockClear();
    server.mockClear();
    return button("Continue to chatgpt.com");
  };
  const stays = async () => {
    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "You are connected" })).toHaveFocus());
    expect(api.go).not.toHaveBeenCalled();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(/If the app is still waiting, connect again from the app\./)).toBeInTheDocument();
  };

  it.each<[string, () => Promise<Response>]>([
    ["the app has used the code", async () => Response.json({ state: "connected", request_id: "r1" })],
    ["this browser holds another request", async () => Response.json({ state: "expired", request_id: "r2" })],
    ["this browser holds no request any more", async () => Response.json({ state: "expired" })],
    ["the server refuses", refusal("RATE_LIMIT_EXCEEDED", 429)],
    ["nobody answers", () => Promise.reject(new TypeError("Failed to fetch"))],
  ])("does not send the code by hand when %s", async (_, answer) => {
    const link = await connected();
    server.mockImplementation(answer);
    await user.click(link);
    expect(server).toHaveBeenCalledExactlyOnceWith("/oauth/request", expect.anything());
    await stays();
  });

  it("does not send the code after a slow answer, nor when the browser has left meanwhile", async () => {
    const link = await connected();
    let late: (answer: Response) => void = () => {};
    server.mockImplementation(() => new Promise((resolve) => (late = resolve)));
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    try {
      act(() => link.click());
      await act(() => vi.advanceTimersByTimeAsync(ASK_MS));
    } finally {
      vi.useRealTimers();
    }
    await stays();
    await act(async () => late(Response.json(UNUSED)));
    await stays();
  });

  it("does not send the code when the app opened while the page was asking", async () => {
    const link = await connected();
    server.mockImplementation(async () => {
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      return Response.json(UNUSED);
    });
    await user.click(link);
    await stays();
  });

  it.each(["pagehide", "visibilitychange"])("forgets the address once the browser has left for the app (%s)", async (event) => {
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    await title("You are connected");
    if (event === "visibilitychange") {
      // Coming to the front is not leaving.
      act(() => void document.dispatchEvent(new Event(event)));
      expect(button("Continue to chatgpt.com")).toBeInTheDocument();
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => void document.dispatchEvent(new Event(event)));
    } else {
      act(() => void window.dispatchEvent(new Event(event)));
    }
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByRole("heading", { name: "You are connected" })).toBeInTheDocument();
    expect(screen.getByText(/Go back to the app to continue\. You can close this tab\. If the app is still waiting/)).toBeInTheDocument();
    expect(api.go).toHaveBeenCalledTimes(1);
  });

  it("sends Full access after a warning", async () => {
    await open();
    await title(/ChatGPT/);
    expect(screen.queryByText(FULL_WARNING)).toBeNull();
    await user.click(screen.getByRole("radio", { name: /Full access/ }));
    expect(screen.getByText(FULL_WARNING)).toBeInTheDocument();
    expect(screen.getByText(`${APP_READS_LINE} ${PLAN_USE_LINE}`)).toBeInTheDocument();
    await user.click(button("Allow"));
    expect(posts()[0][1]).toMatchObject({ level: "full" });
  });

  it("4e: two quick clicks send one request, and Cancel does nothing meanwhile", async () => {
    decide = () => new Promise(() => {});
    await open();
    await title(/ChatGPT/);
    const allow = button("Allow");
    act(() => {
      allow.click();
      allow.click();
      button("Cancel").click();
    });
    expect(posts()).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Allowing" })).toHaveAttribute("aria-busy", "true");
  });

  it("ignores a click that lands as the page appears or comes to the front", async () => {
    await open(READY, { settle: false });
    await title(/ChatGPT/);
    fireEvent.click(button("Allow"));
    // A person who meant it is told what to do.
    expect(screen.getByText("Choose Allow again.").closest('[role="status"]')).not.toBeNull();
    clock += SETTLE_MS - 1;
    fireEvent.click(button("Allow"));
    expect(posts()).toEqual([]);
    clock += 1;
    act(() => void window.dispatchEvent(new Event("focus")));
    fireEvent.click(button("Allow"));
    expect(posts()).toEqual([]);
    clock += SETTLE_MS;
    fireEvent.click(button("Allow"));
    expect(posts()).toHaveLength(1);
    expect(screen.queryByText("Choose Allow again.")).toBeNull();
    await title("You are connected");
  });

  it("opens an app on this device by its own link", async () => {
    decide = async () => Response.json({ redirect_to: "cursor://anysphere.cursor-mcp/oauth/callback?code=c" });
    await open({ ...READY, redirect: { kind: "app", host: "cursor" } });
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    asked = UNUSED;
    await user.click(await screen.findByRole("button", { name: "Open the app" }));
    await waitFor(() => expect(api.go).toHaveBeenCalledTimes(2));
    expect(api.go).toHaveBeenLastCalledWith("cursor://anysphere.cursor-mcp/oauth/callback?code=c");
  });

  it.each(["javascript:alert(1)", "data:text/html,x", " JavaScript:alert(1)", "/relative", undefined, 7])(
    "never follows an answer such as %s",
    async (redirect_to) => {
      decide = async () => Response.json({ redirect_to });
      await open();
      await title(/ChatGPT/);
      await user.click(button("Allow"));
      await title("You are connected");
      expect(api.go).not.toHaveBeenCalled();
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.queryByRole("button")).toBeNull();
    },
  );

  it.each([
    ["REQUEST_EXPIRED", 410, "This request has expired"],
    ["REQUEST_NOT_VALID", 404, "This request is not valid"],
  ])("4d: %s ends the request, with no way to the app", async (code, status, heading) => {
    decide = refusal(code, status);
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    expect(await title(heading)).toHaveFocus();
    expect(api.go).not.toHaveBeenCalled();
    expect(screen.getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(["/dashboard"]);
  });

  it.each([
    ["an error", refusal("INTERNAL", 500)],
    ["another origin", refusal("WRONG_ORIGIN", 403)],
    ["no answer", async () => Promise.reject(new TypeError("Failed to fetch"))],
  ])("stays on the page after %s, and works the next time", async (_name, answer) => {
    decide = answer as typeof decide;
    await open();
    await title(/ChatGPT/);
    await user.click(screen.getByRole("radio", { name: /Full access/ }));
    await user.click(button("Allow"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The app was not connected. Try again.");
    expect(screen.getByRole("radio", { name: /Full access/ })).toBeChecked();
    decide = async () => Response.json({ redirect_to: BACK });
    await user.click(button("Allow"));
    await title("You are connected");
  });

  it("says how to make room at 20 connected apps", async () => {
    decide = refusal("APP_LIMIT_REACHED", 409);
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    expect(await screen.findByRole("alert")).toHaveTextContent("You already have 20 connected apps.");
    const link = screen.getByRole("link", { name: "Open AI agents" });
    expect(link).toHaveAttribute("href", "/account/ai-agents");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it.each(["SIGN_IN_AGAIN", "SIGNED_OUT", "UNAUTHORIZED"])("asks for a sign-in after %s", async (code) => {
    decide = refusal(code, code === "UNAUTHORIZED" ? 401 : 403);
    await open();
    await title(/ChatGPT/);
    await user.click(button("Allow"));
    await waitFor(() => expect(nav.replace).toHaveBeenCalledExactlyOnceWith("/login?next=connect-app"));
  });

  it.each([
    ["VERIFY_EMAIL", { state: "verify_email", request_id: "r1", email: "sarah@acme.com" }, "Verify your email first"],
    ["FINISH_SETUP", { state: "finish_setup", request_id: "r1" }, "Finish setting up PersonPress first"],
  ] as const)("shows what is missing after %s", async (code, next, heading) => {
    decide = refusal(code, 403);
    await open();
    await title(/ChatGPT/);
    asked = next;
    await user.click(button("Allow"));
    expect(await title(heading)).toHaveFocus();
    expect(screen.queryByText("The app was not connected. Try again.")).toBeNull();
  });

  it("shows the page again, from Draft only, when the account changed underneath", async () => {
    decide = refusal("PAGE_OUT_OF_DATE", 409);
    await open();
    await title(/ChatGPT/);
    await user.click(screen.getByRole("radio", { name: /Full access/ }));
    asked = { ...READY, email: "tom@acme.com" };
    await user.click(button("Allow"));
    expect(await screen.findByText("tom@acme.com")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Draft only/ })).toBeChecked();
    expect(screen.getByText("Something changed since you opened this page. Check it again, then choose Allow.")).toBeInTheDocument();
    expect(api.go).not.toHaveBeenCalled();
  });
});

describe("Cancel", () => {
  it("4f: tells the app, and says nothing was connected", async () => {
    decide = async () => Response.json({ redirect_to: "https://chatgpt.com/cb?error=access_denied" });
    await open(READY, { settle: false });
    await title(/ChatGPT/);
    await user.click(button("Cancel"));
    expect(posts()).toEqual([["/oauth/cancel", { request_id: "r1" }]]);
    expect(await title("Nothing was connected")).toHaveFocus();
    expect(api.go).toHaveBeenCalledExactlyOnceWith("https://chatgpt.com/cb?error=access_denied");
    // No code in this one, so nothing to ask first.
    server.mockClear();
    await user.click(button("Continue to chatgpt.com"));
    expect(api.go).toHaveBeenCalledTimes(2);
    expect(server).not.toHaveBeenCalled();
  });

  it("claims nothing when nobody can say what became of the request", async () => {
    await open();
    await title(/ChatGPT/);
    server.mockRejectedValue(new TypeError("Failed to fetch"));
    await user.click(button("Cancel"));
    expect(await title("We could not cancel this request")).toHaveFocus();
    expect(document.body).toHaveTextContent("No app is connected unless you choose Allow.");
    expect(document.body).not.toHaveTextContent("Nothing was connected");
  });

  it("is a no also when the server does not answer", async () => {
    decide = refusal("INTERNAL", 500);
    await open();
    await title(/ChatGPT/);
    await user.click(button("Cancel"));
    await title("Nothing was connected");
    expect(screen.queryByRole("link")).toBeNull();
  });
});

describe("another request opened in the same browser", () => {
  const OTHER: ConsentReady = { ...READY, request_id: "r2", app_name: "Other app", redirect: { kind: "web", host: "other.example" } };
  const outOfDate = async () => {
    expect(await title("This page is out of date")).toHaveFocus();
    expect(document.body).not.toHaveTextContent(/Other app|other\.example/);
    expect(document.body).toHaveTextContent("A newer request was opened in this browser. Continue there, or go back to your AI app and connect again.");
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
    expect(api.go).not.toHaveBeenCalled();
  };

  it.each<ConsentRequest>([
    OTHER,
    { state: "connected", request_id: "r2" },
    { state: "expired", request_id: "r2" },
    { state: "signed_out", request_id: "r2" },
    { state: "invalid" },
    { state: "unavailable" },
  ])("is not shown on this page: %j", async (other) => {
    await open();
    await title(/ChatGPT/);
    asked = other;
    act(() => void window.dispatchEvent(new Event("focus")));
    await outOfDate();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it.each([
    ["Allow", "PAGE_OUT_OF_DATE", 409],
    ["Allow", "REQUEST_EXPIRED", 410],
    ["Cancel", "PAGE_OUT_OF_DATE", 409],
    ["Cancel", "REQUEST_EXPIRED", 410],
  ])("%s answered with %s is about the other one", async (name, code, status) => {
    decide = refusal(code, status);
    await open();
    await title(/ChatGPT/);
    asked = code === "REQUEST_EXPIRED" ? { state: "expired", request_id: "r2" } : OTHER;
    await user.click(button(name));
    await outOfDate();
  });

  it.each(["Allow", "Cancel"])("%s on an old page says what became of its own request", async (name) => {
    decide = refusal("REQUEST_EXPIRED", 410);
    await open();
    await title(/ChatGPT/);
    // Allowed in another tab since.
    asked = { state: "connected", request_id: "r1" };
    await user.click(button(name));
    await title("You are connected");
    expect(screen.queryByText(/Nothing was connected/)).toBeNull();
  });

  it("an old page without a request in the browser has expired", async () => {
    await open();
    await title(/ChatGPT/);
    asked = { state: "expired" };
    act(() => void window.dispatchEvent(new Event("focus")));
    await title("This request has expired");
  });
});

describe("the other states", () => {
  it.each([
    ["expired", "This request has expired", "Go back to your AI app and connect again. If this keeps happening, allow cookies for PersonPress."],
    ["invalid", "This request is not valid", "PersonPress cannot tell which app sent you here. Go back to your AI app and connect again. If you see this again, remove PersonPress from the app and add it again."],
    ["unavailable", "Something went wrong", "Wait a minute, then go back to your AI app and connect again."],
  ] as const)("4g: %s shows no way to an outside address", async (state, heading, body) => {
    const { container } = await open({ state });
    await title(heading);
    expect(container).toHaveTextContent(body);
    expect(screen.getAllByRole("link").map((l) => [l.textContent, l.getAttribute("href")])).toEqual([["Go to PersonPress", "/dashboard"]]);
    expect(api.go).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("says it is connected when the page is opened again, without the used code", async () => {
    await open({ state: "connected" });
    await title("You are connected");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it.each(["signed_out", "sign_in_again"] as const)("4h: %s leads to the login page, and back by a fixed key", async (state) => {
    await open({ state });
    await waitFor(() => expect(nav.replace).toHaveBeenCalledExactlyOnceWith("/login?next=connect-app"));
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("asks for the email to be verified first, and sends it again", async () => {
    const { container } = await open({ state: "verify_email", email: "sarah@acme.com" });
    await title("Verify your email first");
    expect(container).toHaveTextContent("Open the link we sent to sarah@acme.com. Then go back to your AI app and connect again.");
    await user.click(button("Resend email"));
    expect(api.fetchAPI).toHaveBeenCalledWith("/auth/resend-verification", { method: "POST", body: JSON.stringify({ email: "sarah@acme.com" }) });
    expect(await screen.findByText("Sent. It can take a minute to arrive.")).toBeInTheDocument();
    api.fetchAPI.mockRejectedValue(new APIError("x", "RATE_LIMITED", 429));
    await user.click(button("Resend email"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many attempts. Wait a minute and try again.");
  });

  it("asks to finish onboarding first", async () => {
    const { container } = await open({ state: "finish_setup" });
    await title("Finish setting up PersonPress first");
    expect(container).toHaveTextContent("An agent needs a Client to work with. When you finish, go back to your AI app and connect again.");
    expect(screen.getByRole("link", { name: "Continue setup" })).toHaveAttribute("href", "/onboarding");
  });

  it("moves on by itself, with focus on the new heading, when the email was verified in another tab", async () => {
    await open({ state: "verify_email", email: "sarah@acme.com" });
    await title("Verify your email first");
    asked = READY;
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await title('Let "ChatGPT" use PersonPress?')).toHaveFocus();
  });

  it("says it is loading, then lets a failed load be tried again", async () => {
    server.mockImplementationOnce(async () => Response.json({}, { status: 502 }));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ConsentClient />
      </QueryClientProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Loading the request");
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not load this request.");
    await user.click(button("Try again"));
    await title(/ChatGPT/);
  });
});

describe("Use another account", () => {
  it("signs out, keeps the request and shows the login page", async () => {
    await open();
    await title(/ChatGPT/);
    await user.click(button("Use another account"));
    expect(api.fetchAPI).toHaveBeenCalledWith("/auth/logout", { method: "POST" });
    expect(nav.push).toHaveBeenCalledExactlyOnceWith("/login?next=connect-app");
    expect(posts()).toEqual([]);
  });

  it("shows the login page also when signing out failed", async () => {
    api.fetchAPI.mockRejectedValue(new Error("boom"));
    await open();
    await title(/ChatGPT/);
    await user.click(button("Use another account"));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/login?next=connect-app"));
  });
});

describe("the page", () => {
  it("has its own title, stays out of search, and is a 404 while the switch is off", () => {
    expect(metadata).toMatchObject({ title: "Connect an AI app", robots: { index: false } });
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(() => ConsentPage()).toThrow("NEXT_NOT_FOUND");
  });

  it("follows the copy rules", () => {
    const place = { kind: "web", host: "chatgpt.com" } as const;
    const texts = JSON.stringify([
      Object.values(consent).filter((v) => typeof v === "string"),
      Object.values(consent.CONSENT_SCREENS),
      consent.CONSENT_SCREENS.verify.body("a@example.com"),
      consent.consentTitle("x"),
      consent.consentTitle(null),
      consent.notCheckedBody(place),
      consent.notCheckedBody({ kind: "app", host: "cursor" }),
    ]);
    expect(texts).not.toMatch(/[\u2013\u2014!]|--/);
    expect(within(document.body).queryAllByRole("dialog")).toEqual([]);
  });
});
