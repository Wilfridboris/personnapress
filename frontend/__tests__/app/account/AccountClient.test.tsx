import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AccountClient, DELETE_ACCOUNT_DESCRIPTION, safeDeletedRedirect } from "@/app/(app)/account/AccountClient";

const mockReplace = vi.hoisted(() => vi.fn());
const mockPush = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace, refresh: vi.fn() }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));

const api = vi.hoisted(() => ({
  getPlan: vi.fn(),
  getMe: vi.fn(),
  deleteAccount: vi.fn(),
  fetchAPI: vi.fn(),
}));

vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  }
  return {
    APIError,
    fetchAPI: api.fetchAPI,
    subscriptionsApi: { getMe: api.getPlan },
    accountApi: { getMe: api.getMe, deleteAccount: api.deleteAccount },
  };
});

const mockLogout = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({ logout: mockLogout }));

vi.mock("@/app/(app)/account/PlanPickerClient", () => ({
  PlanPickerClient: () => <div>Plan picker</div>,
}));

const PLAN = {
  plan_tier: "growth",
  status: "active",
  campaigns_used: 3,
  clients_count: 1,
  image_gen_used: 2,
  roadmaps_used: 0,
  billing_cycle_start: "2026-12-01T00:00:00",
  billing_cycle_end: "2026-12-31T00:00:00",
  plan_limits: { campaigns: 30, clients: 5, image_gens: 30, roadmaps: 4 },
};

let queryClient: QueryClient;

function renderAccount() {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AccountClient />
    </QueryClientProvider>
  );
}

async function openDeleteDialog() {
  const trigger = await screen.findByRole("button", { name: "Delete account" });
  await waitFor(() => expect(trigger).toBeEnabled());
  fireEvent.click(trigger);
  return screen.getByRole("dialog");
}

function confirmButton() {
  const dialog = screen.getByRole("dialog");
  return Array.from(dialog.querySelectorAll("button")).find(
    (b) => b.textContent === "Delete account" || b.textContent === "Deleting..."
  ) as HTMLButtonElement;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getPlan.mockResolvedValue(PLAN);
  api.getMe.mockResolvedValue({ email: "Owner@Example.com", has_password: true });
});

describe("AccountClient", () => {
  it("shows who is signed in and the plan", async () => {
    renderAccount();
    expect(await screen.findByText("Owner@Example.com")).toBeInTheDocument();
    expect(screen.getByText(/Signed in as/)).toBeInTheDocument();
    expect(await screen.findByText("Growth")).toBeInTheDocument();
    expect(screen.getByText(DELETE_ACCOUNT_DESCRIPTION)).toBeInTheDocument();
  });

  it("shows an error with Try again when the plan fails, and the rest still works", async () => {
    api.getPlan.mockRejectedValueOnce(new Error("Subscription not found."));
    renderAccount();
    expect(await screen.findByText("We could not load your plan.")).toBeInTheDocument();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();

    // Log out, Delete and Support are still there.
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(mockLogout).toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Help & Support" })).toHaveAttribute("href", "/account/support");
    await openDeleteDialog();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    api.getPlan.mockResolvedValueOnce(PLAN);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Growth")).toBeInTheDocument();
  });

  it("keeps confirm disabled until the typed email matches (case-insensitive)", async () => {
    renderAccount();
    await openDeleteDialog();
    expect(screen.getByRole("heading", { name: "Delete your account?" })).toBeInTheDocument();
    const email = screen.getByLabelText("Type your email to confirm");
    expect(confirmButton()).toBeDisabled();
    fireEvent.change(email, { target: { value: "owner@example" } });
    expect(confirmButton()).toBeDisabled();
    fireEvent.change(email, { target: { value: " owner@EXAMPLE.com " } });
    // The account has a password: confirm waits for it too.
    expect(confirmButton()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pass" } });
    expect(confirmButton()).toBeEnabled();
  });

  it("shows the password field only when the account has a password", async () => {
    renderAccount();
    await openDeleteDialog();
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
  });

  it("hides the password field for a Google-only account and sends no password", async () => {
    api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
    api.deleteAccount.mockResolvedValue({ redirect_url: "/login?deleted=1" });
    renderAccount();
    await openDeleteDialog();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    fireEvent.click(confirmButton());
    await waitFor(() => expect(api.deleteAccount).toHaveBeenCalledWith("owner@example.com", null));
  });

  it("deletes, clears the cache and goes to the login notice", async () => {
    let resolve: (v: unknown) => void = () => {};
    api.deleteAccount.mockReturnValue(new Promise((r) => (resolve = r)));
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pass" } });
    const order: string[] = [];
    const clear = vi.spyOn(queryClient, "clear").mockImplementation(() => {
      order.push("clear");
    });
    mockReplace.mockImplementation(() => order.push("replace"));
    fireEvent.click(confirmButton());

    await waitFor(() => expect(confirmButton()).toHaveTextContent("Deleting..."));
    expect(confirmButton()).toBeDisabled();
    expect(api.deleteAccount).toHaveBeenCalledWith("owner@example.com", "secret-pass");

    resolve({ redirect_url: "/login?deleted=1" });
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login?deleted=1"));
    expect(clear).toHaveBeenCalled();
    // Navigate first, then clear, so no query refetches without a cookie.
    expect(order).toEqual(["replace", "clear"]);
  });

  it.each([
    [400, "The email or password does not match this account."],
    [502, "We could not cancel your subscription, so nothing was deleted. Try again or contact support."],
  ])("shows the %s error inline in the dialog", async (status, message) => {
    const { APIError } = await import("@/lib/api");
    api.deleteAccount.mockRejectedValue(new APIError(message, "X", status));
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(confirmButton());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(message);
    expect(screen.getByRole("dialog")).toContainElement(alert);
    expect(mockReplace).not.toHaveBeenCalled();
    expect(confirmButton()).toHaveTextContent("Delete account");
  });

  it("shows the rate limit copy on 429", async () => {
    const { APIError } = await import("@/lib/api");
    api.deleteAccount.mockRejectedValue(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(confirmButton());
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many attempts. Wait a minute and try again."
    );
  });

  it("includes the note about posts already published", () => {
    expect(DELETE_ACCOUNT_DESCRIPTION).toBe(
      "Delete your account and everything in it: clients, content, connections, files and scheduled posts. Posts already published on other platforms stay there. Any paid subscription is cancelled now with no refund. This cannot be undone."
    );
  });

  it("sends one request when Enter and a click both submit", async () => {
    let resolve: (v: unknown) => void = () => {};
    api.deleteAccount.mockReturnValue(new Promise((r) => (resolve = r)));
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    const password = screen.getByLabelText("Password");
    fireEvent.change(password, { target: { value: "secret-pass" } });
    fireEvent.submit(password.closest("form")!);
    fireEvent.submit(password.closest("form")!);
    fireEvent.click(confirmButton());
    expect(api.deleteAccount).toHaveBeenCalledTimes(1);
    resolve({ redirect_url: "/login?deleted=1" });
    await waitFor(() => expect(mockReplace).toHaveBeenCalledTimes(1));
  });

  it("pressing Enter in the form submits once", async () => {
    api.deleteAccount.mockResolvedValue({ redirect_url: "/login?deleted=1" });
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    const password = screen.getByLabelText("Password");
    fireEvent.change(password, { target: { value: "secret-pass" } });
    fireEvent.submit(password.closest("form")!);
    await waitFor(() => expect(api.deleteAccount).toHaveBeenCalledTimes(1));
    expect(api.deleteAccount).toHaveBeenCalledWith("owner@example.com", "secret-pass");
  });

  it("ignores an unsafe redirect from the server", async () => {
    api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
    api.deleteAccount.mockResolvedValue({ redirect_url: "https://evil.example/login" });
    renderAccount();
    await openDeleteDialog();
    fireEvent.change(screen.getByLabelText("Type your email to confirm"), {
      target: { value: "owner@example.com" },
    });
    fireEvent.click(confirmButton());
    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login?deleted=1"));
  });

  it.each([
    [undefined, "/login?deleted=1"],
    ["/login?deleted=1", "/login?deleted=1"],
    ["/login", "/login"],
    ["//evil.example/login", "/login?deleted=1"],
    ["/login.evil", "/login?deleted=1"],
    ["/dashboard", "/login?deleted=1"],
  ])("safeDeletedRedirect(%s) is %s", (input, expected) => {
    expect(safeDeletedRedirect(input)).toBe(expected);
  });

  it.each([[""], ["not a date"], [undefined]])("hides the renewal line for billing_cycle_end %s", async (end) => {
    api.getPlan.mockResolvedValue({ ...PLAN, billing_cycle_end: end });
    renderAccount();
    expect(await screen.findByText("Growth")).toBeInTheDocument();
    expect(screen.queryByText(/Renews/)).not.toBeInTheDocument();
  });
});
