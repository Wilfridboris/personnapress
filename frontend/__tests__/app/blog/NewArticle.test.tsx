import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { NewArticle } from "@/app/(app)/blog/new-article";
import { APIError, articlesApi, subscriptionsApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { Article } from "@/lib/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

let clientState = {
  activeClientId: "client-1" as string | null,
  clients: [{ id: "client-1", name: "Acme" }],
  isInitialized: true,
  loadFailed: false,
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: typeof clientState) => unknown) => selector(clientState),
}));

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  articlesApi: { create: vi.fn() },
  subscriptionsApi: { getMe: vi.fn() },
}));

const created = { id: "a1", title: "Field notes" } as Article;

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <NewArticle />
    </QueryClientProvider>,
  );
  return qc;
}

const start = () => fireEvent.click(screen.getByRole("button", { name: "Start writing" }));
const typeTitle = (value: string) => fireEvent.change(screen.getByLabelText("Title"), { target: { value } });

beforeEach(() => {
  vi.clearAllMocks();
  clientState = { activeClientId: "client-1", clients: [{ id: "client-1", name: "Acme" }], isInitialized: true, loadFailed: false };
  vi.mocked(subscriptionsApi.getMe).mockResolvedValue({ status: "active" } as never);
  useUIStore.setState({ upgradePromptMessage: null });
});

describe("New article", () => {
  it("offers both ways to write, for the active Client", () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "New article" })).toBeInTheDocument();
    expect(screen.getByText("For Acme")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Write it myself" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Write with AI" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start from notes" })).toHaveAttribute("href", "/campaigns/new?type=blog_full");
    expect(screen.getByRole("link", { name: "Back to Blog" })).toHaveAttribute("href", "/articles");
  });

  it("makes the article and opens its editor", async () => {
    vi.mocked(articlesApi.create).mockResolvedValue(created);
    const qc = renderPage();
    typeTitle("  Field notes ");
    start();
    await waitFor(() => expect(push).toHaveBeenCalledWith("/articles/a1"));
    expect(articlesApi.create).toHaveBeenCalledWith({ client_id: "client-1", title: "Field notes" });
    expect(qc.getQueryData(["article", "a1"])).toEqual(created);
    // Busy until the editor opens: a second press makes no second article.
    fireEvent.click(screen.getByRole("button", { name: "Opening the editor" }));
    fireEvent.submit(screen.getByLabelText("Title").closest("form")!);
    expect(articlesApi.create).toHaveBeenCalledTimes(1);
  });

  it("asks for a title at the field, and drops the error once typing starts", () => {
    renderPage();
    typeTitle("   ");
    start();
    const title = screen.getByLabelText("Title");
    expect(title).toHaveAccessibleDescription("Give the article a title.");
    expect(title).toHaveAttribute("aria-invalid", "true");
    expect(title).toHaveFocus();
    expect(articlesApi.create).not.toHaveBeenCalled();
    typeTitle("A");
    expect(title).not.toHaveAttribute("aria-invalid");
  });

  it("shows the server's message and keeps the title", async () => {
    vi.mocked(articlesApi.create).mockRejectedValue(new APIError("The title is too long.", "INVALID", 422));
    renderPage();
    typeTitle("Field notes");
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent("The title is too long.");
    expect(screen.getByLabelText("Title")).toHaveValue("Field notes");
    expect(push).not.toHaveBeenCalled();
  });

  it("opens the upgrade prompt when the plan does not allow it", async () => {
    vi.mocked(articlesApi.create).mockRejectedValue(new APIError("Your trial has ended.", "TRIAL_EXPIRED", 403));
    renderPage();
    typeTitle("Field notes");
    start();
    await waitFor(() => expect(useUIStore.getState().upgradePromptMessage).toBe("Your trial has ended."));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText("Title")).toHaveValue("Field notes");
  });

  it.each([
    ["the answer was lost", new APIError("Failed to fetch", "NETWORK_ERROR", 0)],
    ["the server broke", new APIError("Internal Server Error", "UNKNOWN_ERROR", 500)],
  ])("does not say it was not created when %s, and points to Blog", async (_when, error) => {
    vi.mocked(articlesApi.create).mockRejectedValue(error);
    renderPage();
    typeTitle("Field notes");
    start();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("the article may already be there");
    expect(alert).not.toHaveTextContent(/not created|Internal Server Error/);
    expect(screen.getByRole("link", { name: "Open Blog" })).toHaveAttribute("href", "/articles");
    expect(screen.getByLabelText("Title")).toHaveValue("Field notes");
  });

  it("does not ask for a Client when the Clients did not load", () => {
    clientState = { activeClientId: null, clients: [], isInitialized: true, loadFailed: true };
    renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("Your Clients could not be loaded.");
    expect(screen.queryByRole("link", { name: "New client" })).toBeNull();
  });

  it("asks for a Client first when there is none", () => {
    clientState = { activeClientId: null, clients: [], isInitialized: true, loadFailed: false };
    renderPage();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
    expect(screen.queryByLabelText("Title")).toBeNull();
  });
});
