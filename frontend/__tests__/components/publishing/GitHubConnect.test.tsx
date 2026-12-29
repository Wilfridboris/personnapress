import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { GitHubConnect } from "@/components/publishing/GitHubConnect";
import { APIError, publishingApi } from "@/lib/api";
import { GITHUB_NOTICES } from "@/lib/githubSignIn";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { PlatformConnectionStatus } from "@/lib/types";

const { leaveFor } = vi.hoisted(() => ({ leaveFor: vi.fn() }));
vi.mock("@/lib/githubSignIn", async (original) => ({ ...(await original<object>()), leaveFor }));

const START = "/api/auth/github?client_id=c1";
const proofRequired = () => new APIError("Sign in to GitHub first.", "GITHUB_PROOF_REQUIRED", 403);
const fetchMock = vi.fn();

const account = (id: string, login: string, repositories: number, extra = {}) => ({
  installation_id: id, login, type: "Organization", repositories, state: "ok", keeps_repository: false, in_use: false, ...extra,
});

const choose = (accounts: unknown[], extra = {}) => ({
  status: "choose", proof: "sealed", accounts, preselected: null, missing: null, current_repository: null, ...extra,
});

const FLOW = "ab".repeat(8);
const connected = (account_identifier: string | null = null) => ({ platform: "github_pages", connected: true, account_identifier });
const toasts = () => useUIStore.getState().toasts.map((t) => t.message);
const refusal = (code: string, status = 409) => new APIError(`Refused: ${code}`, code, status);

function show(connection: Partial<PlatformConnectionStatus> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <GitHubConnect clientId="c1" connection={{ platform: "github_pages", connected: false, ...connection }} />
    </QueryClientProvider>,
  );
}

/** Mount as the page GitHub's sign-in returns to. */
function comeBack(outcome: unknown, status = 200, connection: Partial<PlatformConnectionStatus> = {}) {
  window.history.replaceState(null, "", `/clients/c1/connections?github=${FLOW}&keep=1`);
  fetchMock.mockResolvedValue(new Response(JSON.stringify(outcome), { status }));
  return show(connection);
}

beforeEach(() => {
  leaveFor.mockReset();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  window.history.replaceState(null, "", "/");
  useUIStore.setState({ toasts: [] });
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Connect GitHub", () => {
  it.each([
    ["nothing is known yet", null],
    ["the known account has no proof", proofRequired()],
  ])("starts the sign-in when %s", async (_name, refusal) => {
    vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: refusal ? "7" : null });
    vi.spyOn(publishingApi, "connectGithubDirect").mockRejectedValue(refusal);
    show();
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(START));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("connects a proven account without leaving", async () => {
    vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: "7" });
    const connect = vi.spyOn(publishingApi, "connectGithubDirect").mockResolvedValue(connected());
    show();
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
    await waitFor(() => expect(connect).toHaveBeenCalledWith("c1", "7"));
    expect(publishingApi.getExistingGithubInstallationId).toHaveBeenCalledWith("c1");
    await waitFor(() => expect(toasts()).toEqual(["GitHub connected. Choose a repository to publish to."]));
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it("says where posts go when the repository stayed chosen", async () => {
    vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: "7" });
    vi.spyOn(publishingApi, "connectGithubDirect").mockResolvedValue(connected("acme/blog"));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
    await waitFor(() => expect(toasts()).toEqual(["GitHub connected. Posts go to acme/blog."]));
  });

  it.each(["GITHUB_INSTALLATION_GONE", "GITHUB_CHOICE_REQUIRED"])("lets the person choose on GitHub after %s", async (code) => {
    vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: "7" });
    vi.spyOn(publishingApi, "connectGithubDirect").mockRejectedValue(refusal(code));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows any other refusal and stays", async () => {
    vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: "7" });
    vi.spyOn(publishingApi, "connectGithubDirect").mockRejectedValue(refusal("GITHUB_TOKEN_EXCHANGE_FAILED", 400));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Refused");
    expect(leaveFor).not.toHaveBeenCalled();
  });
});

describe("back from GitHub's sign-in", () => {
  it("says it is connected and cleans the address", async () => {
    comeBack({ status: "connected", account_identifier: null });
    expect(window.location.search).toBe("?keep=1");
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/github/finish");
    expect(JSON.parse(String(fetchMock.mock.calls[0][1].body))).toEqual({ client_id: "c1", flow: FLOW });
    await waitFor(() => expect(toasts()).toEqual(["GitHub connected. Choose a repository to publish to."]));
  });

  it("goes to the install page when nothing is installed", async () => {
    comeBack({ status: "install" });
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(`${START}&install=1`));
  });

  it("explains an account GitHub does not list yet, and a refusal", async () => {
    const first = comeBack({ status: "not_listed" });
    expect((await screen.findByText(/has not confirmed the installation yet/)).closest("[role=status]")).toHaveTextContent(
      "If an owner has to approve it, wait for that, then try again.",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    first.unmount();
    comeBack({ detail: { error: { code: "GITHUB_SIGN_IN_FAILED", message: "GitHub did not confirm your sign-in." } } }, 502);
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub did not confirm your sign-in.");
    expect(toasts()).toEqual([]);
  });

  it("shows the refusal of our own server, which has another shape", async () => {
    comeBack({ error: { code: "GITHUB_SIGN_IN_LOST", message: "This GitHub sign-in is no longer valid." } }, 409);
    expect(await screen.findByRole("alert")).toHaveTextContent("This GitHub sign-in is no longer valid.");
  });

  it("does not start again by itself when the account is gone", async () => {
    comeBack({ detail: { error: { code: "GITHUB_INSTALLATION_GONE", message: "The app was removed." } } }, 409);
    expect(await screen.findByRole("alert")).toHaveTextContent("The app was removed.");
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it.each([
    [false, "already has PersonPress. To connect it here"],
    [true, "Your changes on GitHub are loaded"],
  ])("explains a change on GitHub that names no account (connected: %s)", async (isConnected, text) => {
    const list = vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({ repos: [] });
    window.history.replaceState(null, "", "/clients/c1/connections?github=updated");
    show({ connected: isConnected });
    const notice = (await screen.findByText(new RegExp(text))).closest("[role=status]");
    expect(notice).toHaveTextContent("remove PersonPress from that account on GitHub, then install it again. That cuts off every other connection");
    expect(notice).toHaveTextContent("write to support@personnapress.com");
    expect(window.location.search).toBe("");
    expect(fetchMock).not.toHaveBeenCalled();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(isConnected ? 1 : 0));
  });

  it("lets the person choose, and sends the proof with the choice", async () => {
    const connect = vi.spyOn(publishingApi, "connectGithubDirect").mockResolvedValue(connected());
    comeBack(choose([
      account("1", "sam", 1, { type: "User" }), account("2", "acme", 12),
      account("3", "other", 0, { state: "read_only" }), account("4", "sleepy", 0, { state: "suspended" }),
      account("5", "sso", 0, { state: "closed" }), account("6", "slow", 0, { state: "failed" }),
    ], { preselected: "2" }));
    expect(await screen.findByRole("dialog", { name: "Choose a GitHub account" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "acme" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "sam" })).toHaveAccessibleDescription("Personal account, 1 repository you can write to");
    expect(screen.getByRole("radio", { name: "acme" })).toHaveAccessibleDescription("Organization, 12 repositories you can write to");
    // Every blocked account can be read again, also when another one can be chosen.
    expect(screen.getByRole("button", { name: "Check my accounts again" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "other" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("radio", { name: "sleepy" })).toHaveAccessibleDescription(/suspended/);
    expect(screen.getByRole("radio", { name: "other" })).toHaveAccessibleDescription(/cannot write/);
    expect(screen.getByRole("radio", { name: "sso" })).toHaveAccessibleDescription(/single sign-on/);
    expect(screen.getByRole("radio", { name: "slow" })).toHaveAccessibleDescription(/did not answer/);
    fireEvent.click(screen.getByRole("radio", { name: "other" }));
    fireEvent.click(screen.getByRole("radio", { name: "sam" }));
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(connect).toHaveBeenCalledWith("c1", "1", "sealed"));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("gets a new list when the choice came too late, and shows any other refusal", async () => {
    const connect = vi.spyOn(publishingApi, "connectGithubDirect").mockRejectedValueOnce(new Error("Not this one."));
    comeBack(choose([account("1", "sam", 1), account("2", "acme", 2)]));
    const button = await screen.findByRole("button", { name: "Connect" });
    expect(button).toHaveAccessibleDescription("Choose an account first.");
    fireEvent.click(button);
    expect(connect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("radio", { name: "acme" }));
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not this one.");
    connect.mockRejectedValueOnce(proofRequired());
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`));
  });

  it("says which account is gone, and offers to read them again", async () => {
    vi.spyOn(publishingApi, "connectGithubDirect").mockRejectedValue(refusal("GITHUB_INSTALLATION_GONE"));
    comeBack(choose([account("1", "sam", 1), account("2", "acme", 2)], { preselected: "2" }));
    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("PersonPress cannot open acme any more. Choose another account.");
    expect(screen.getByRole("radio", { name: "acme" })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: "acme" })).toHaveAccessibleDescription(
      "PersonPress was removed or suspended here. An owner can put it back on GitHub.",
    );
    expect(screen.getByRole("radio", { name: "sam" })).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Check my accounts again" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
  });

  it("offers another account when none can be used", async () => {
    comeBack(choose([account("3", "other", 0, { state: "read_only" })]));
    fireEvent.click(await screen.findByRole("button", { name: "Add an account on GitHub" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&install=1`);
    expect(screen.queryByRole("button", { name: "Connect" })).not.toBeInTheDocument();
    // Busy until the browser is gone, and nothing else can be started.
    expect(screen.getByRole("button", { name: "Opening GitHub" })).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("button", { name: "Check my accounts again" })).toBeDisabled();
  });

  it("offers to read the accounts again when GitHub did not let us or did not answer", async () => {
    comeBack(choose([account("5", "sso", 0, { state: "closed" })]));
    fireEvent.click(await screen.findByRole("button", { name: "Check my accounts again" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
  });

  it("preselects nothing while the account just added is not listed", async () => {
    comeBack(choose([account("1", "sam", 1)], { missing: "42" }));
    expect(await screen.findByText(/does not list the account you just added yet/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "sam" })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Connect" })).toHaveAccessibleDescription("Choose an account first.");
    // Read out with the dialog, which does not open on its Close button.
    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(/You pick the repository next\. GitHub does not list/);
    expect(screen.getByText("You pick the repository next.")).toHaveFocus();
    // The new account's number goes along, so it is preselected once GitHub lists it.
    fireEvent.click(screen.getByRole("button", { name: "Check my accounts again" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1&installation=42`);
  });

  it("warns before a choice takes the place of the repository in use", async () => {
    comeBack(choose(
      [account("1", "acme", 4, { keeps_repository: true, in_use: true }), account("2", "sam", 1)],
      { current_repository: "acme/blog" },
    ));
    const dialog = await screen.findByRole("dialog", { name: "Choose a GitHub account" });
    expect(dialog).toHaveTextContent("Posts go to acme/blog now.");
    expect(screen.getByRole("radio", { name: "acme" })).toHaveAccessibleDescription(/In use now/);
    fireEvent.click(screen.getByRole("radio", { name: "acme" }));
    expect(dialog).not.toHaveTextContent("Posts will stop");
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    fireEvent.click(screen.getByRole("radio", { name: "sam" }));
    // Under a long list the warning starts out of sight.
    expect(scroll.mock.contexts[0]).toHaveTextContent("Posts will stop going to acme/blog");
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
    expect(dialog).toHaveTextContent("Posts will stop going to acme/blog");
    expect(dialog).toHaveTextContent("Nothing is published to GitHub Pages until you pick a repository of sam.");
  });

  it("brings the card into view, and gives it the focus back after the dialog", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    comeBack(choose([account("1", "sam", 1), account("2", "acme", 2)]));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(scroll.mock.contexts[0]).toBe(screen.getByRole("article"));
    expect(screen.getByRole("heading", { name: "GitHub Pages" })).toHaveFocus();
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  });

  it.each(Object.entries(GITHUB_NOTICES))("says %s on the card, not in a toast", async (key, notice) => {
    window.history.replaceState(null, "", `/clients/c1/connections?github=${key}`);
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent(notice.text);
    expect(window.location.search).toBe("");
    expect(toasts()).toEqual([]);
  });

  it.each(["Send+us+your+password", "constructor", "connected"])("shows no words from the address (%s)", async (value) => {
    window.history.replaceState(null, "", `/clients/c1/connections?github=${value}`);
    show();
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("remembers that an owner was asked, for this Client, until it is connected", async () => {
    const asked = /GitHub asked an owner of the organization to approve PersonPress\. Once they have, come back and click Connect GitHub\./;
    window.history.replaceState(null, "", "/clients/c1/connections?github=requested");
    show().unmount();
    const later = show();
    expect(screen.getByText(asked)).toBeInTheDocument();
    later.unmount();
    vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({ repos: [] });
    show({ connected: true }).unmount();
    show();
    expect(screen.queryByText(asked)).not.toBeInTheDocument();
  });

  it("does not ask a connected card to connect after another account was requested", async () => {
    window.history.replaceState(null, "", "/clients/c1/connections?github=requested");
    show({ connected: true, account_identifier: "acme/blog" });
    expect(await screen.findByText(/come back and choose that account here/)).toBeInTheDocument();
    expect(window.localStorage).toHaveLength(0);
  });
});

describe("the repository list", () => {
  it("offers another account when the app was removed there", async () => {
    vi.spyOn(publishingApi, "listGitHubRepos").mockRejectedValue(refusal("GITHUB_INSTALLATION_GONE"));
    show({ connected: true });
    fireEvent.click(await screen.findByRole("button", { name: "Choose a GitHub account" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
    // Not "Connected": nothing can be published.
    expect(screen.getByRole("article")).toHaveAttribute("data-connection-status", "reconnect_needed");
    expect(screen.queryByText(/Not finished/)).not.toBeInTheDocument();
  });

  it("tries again after a failure that can pass", async () => {
    const list = vi.spyOn(publishingApi, "listGitHubRepos").mockRejectedValue(new Error("down"));
    show({ connected: true });
    const button = await screen.findByRole("button", { name: "Try again" }, { timeout: 5000 });
    list.mockResolvedValue({ repos: [{ full_name: "acme/blog", private: false }] });
    fireEvent.click(button);
    expect(await screen.findByRole("option", { name: "acme/blog" })).toBeInTheDocument();
    // The list's owner names an account from before the name was stored.
    expect(screen.getByRole("heading", { name: "GitHub Pages, acme" })).toBeInTheDocument();
  });

  it("asks for the sign-in when the API needs it", async () => {
    const list = vi.spyOn(publishingApi, "listGitHubRepos").mockRejectedValue(proofRequired());
    show({ connected: true });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in to GitHub" }));
    expect(leaveFor).toHaveBeenCalledWith(START);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("saves nothing before the button is clicked", async () => {
    vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({
      repos: [{ full_name: "acme/a", private: false }, { full_name: "acme/b", private: true }],
    });
    const select = vi.spyOn(publishingApi, "selectGitHubRepo").mockResolvedValue({ platform: "github_pages", connected: true, account_identifier: "acme/b" });
    const detect = vi.spyOn(publishingApi, "detectFramework").mockRejectedValue(new Error("down"));
    show({ connected: true, github_account: "acme" });
    expect(screen.getByText("Not finished: choose a repository before anything can be published.")).toBeInTheDocument();
    const list = await screen.findByLabelText("Repository to publish to");
    expect(screen.getByRole("button", { name: "Use this repository" })).toHaveAccessibleDescription("Choose a repository first.");
    fireEvent.change(list, { target: { value: "acme/a" } });
    fireEvent.change(list, { target: { value: "acme/b" } });
    expect(select).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Use this repository" }));
    await waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith("c1", "acme/b"));
    await waitFor(() => expect(toasts()).toEqual(["Posts go to acme/b."]));
    expect(detect).toHaveBeenCalledTimes(1);
  });

  it("keeps the pick when saving fails", async () => {
    vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({ repos: [{ full_name: "acme/a", private: false }] });
    vi.spyOn(publishingApi, "selectGitHubRepo").mockRejectedValue(new Error("Not now."));
    show({ connected: true });
    fireEvent.change(await screen.findByLabelText("Repository to publish to"), { target: { value: "acme/a" } });
    fireEvent.click(screen.getByRole("button", { name: "Use this repository" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not now.");
    expect(screen.getByLabelText("Repository to publish to")).toHaveValue("acme/a");
  });

  it("offers to add a repository when there is none, without a label over nothing", async () => {
    vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({ repos: [] });
    show({ connected: true });
    fireEvent.click(await screen.findByRole("button", { name: "Add repositories on GitHub" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&install=1`);
    expect(screen.queryByText("Repository to publish to")).not.toBeInTheDocument();
  });

  it("offers another account under the list", async () => {
    vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({ repos: [{ full_name: "acme/blog", private: true }] });
    show({ connected: true });
    fireEvent.click(await screen.findByRole("button", { name: "Refresh this list or use another GitHub account" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
  });
});

describe("a card with a repository", () => {
  const healthy = { connected: true, account_identifier: "acme/blog", github_account: "acme" };

  it("lets the person change where it posts", async () => {
    const list = vi.spyOn(publishingApi, "listGitHubRepos").mockResolvedValue({
      repos: [{ full_name: "acme/blog", private: false }, { full_name: "acme/docs", private: false }],
    });
    show(healthy);
    expect(list).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
    expect(await screen.findByLabelText("Repository to publish to")).toHaveValue("acme/blog");
    expect(screen.getByRole("button", { name: "Use this repository" })).toHaveAccessibleDescription("Posts already go to this repository.");
    expect(screen.queryByRole("button", { name: "Scan repository for framework" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep the current repository" }));
    expect(screen.queryByLabelText("Repository to publish to")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
    fireEvent.click(await screen.findByRole("button", { name: "Refresh this list or use another GitHub account" }));
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
  });

  it("points at that in the Disconnect dialog", () => {
    show(healthy);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect GitHub Pages" }));
    expect(screen.getByRole("dialog")).toHaveTextContent('choose "Change where it posts" instead');
  });

  it("says when the framework could not be checked, and checks again", async () => {
    const detect = vi.spyOn(publishingApi, "detectFramework").mockRejectedValue(new Error("down"));
    show(healthy);
    fireEvent.click(screen.getByRole("button", { name: "Scan repository for framework" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not check the repository for its framework.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(detect).toHaveBeenCalledTimes(2));
  });

  it("shows no scan and no change while a reconnect is needed", () => {
    show({ ...healthy, health: "reconnect_needed", reconnect_reason: "signed_out" });
    expect(screen.getByText("GitHub no longer accepts this connection.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Scan repository|Change where/ })).not.toBeInTheDocument();
  });

  it("is not called connected when a scan finds the app gone", async () => {
    vi.spyOn(publishingApi, "detectFramework").mockRejectedValue(refusal("GITHUB_INSTALLATION_GONE"));
    show(healthy);
    fireEvent.click(screen.getByRole("button", { name: "Scan repository for framework" }));
    fireEvent.click(await screen.findByRole("button", { name: "Choose a GitHub account" }));
    expect(screen.getByRole("article")).toHaveAttribute("data-connection-status", "reconnect_needed");
    expect(leaveFor).toHaveBeenCalledWith(`${START}&choose=1`);
  });
});

it("stays busy while the browser leaves, and is ready again when Back brings the page out of memory", async () => {
  vi.spyOn(publishingApi, "getExistingGithubInstallationId").mockResolvedValue({ installation_id: null });
  show();
  fireEvent.click(screen.getByRole("button", { name: "Connect GitHub" }));
  await waitFor(() => expect(leaveFor).toHaveBeenCalled());
  expect(screen.getByRole("button", { name: "Opening GitHub" })).toHaveAttribute("aria-busy", "true");
  fireEvent(window, Object.assign(new Event("pageshow"), { persisted: true }));
  expect(screen.getByRole("button", { name: "Connect GitHub" })).not.toHaveAttribute("aria-busy");
});
