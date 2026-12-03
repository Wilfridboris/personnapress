import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  AccountClient,
  DELETE_ACCOUNT_DESCRIPTION,
  EXPORT_DESCRIPTION,
  EXPORT_REVOKE_DELAY_MS,
  exportFileName,
  safeDeletedRedirect,
} from "@/app/(app)/account/AccountClient";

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
  exportData: vi.fn(),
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
    accountApi: { getMe: api.getMe, deleteAccount: api.deleteAccount, exportData: api.exportData },
  };
});

const mockLogout = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({ logout: mockLogout }));

vi.mock("@/app/(app)/account/PlanPickerClient", () => ({
  // The real picker renders the #choose-plan section (see PlanPickerClient.test.tsx).
  PlanPickerClient: ({ currentTier, trialEnded }: { currentTier: string | null; trialEnded?: boolean }) => (
    <section
      id="choose-plan"
      data-testid="plan-picker"
      data-current-tier={currentTier ?? "none"}
      data-trial-ended={String(!!trialEnded)}
    >
      Plan picker
    </section>
  ),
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

const createObjectUrl = vi.fn<(blob: Blob) => string>(() => "blob:export-1");
const revokeObjectUrl = vi.fn<(url: string) => void>();

function renderAccount() {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AccountClient createObjectUrl={createObjectUrl} revokeObjectUrl={revokeObjectUrl} />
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
  // The confirm Button renders its label and loading layers; one is aria-hidden.
  return within(dialog).getByRole("button", { name: /^(Delete account|Deleting\.\.\.)$/ }) as HTMLButtonElement;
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

    await waitFor(() => expect(confirmButton()).toHaveAccessibleName("Deleting..."));
    expect(confirmButton()).toHaveAttribute("aria-disabled", "true");
    expect(confirmButton()).toHaveAttribute("aria-busy", "true");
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
    expect(confirmButton()).toHaveAccessibleName("Delete account");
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
  describe("Choose plan block", () => {
    const originalScrollIntoView = Element.prototype.scrollIntoView;
    let scrollIntoView: ReturnType<typeof vi.fn>;

    beforeEach(() => {
      scrollIntoView = vi.fn();
      Element.prototype.scrollIntoView = scrollIntoView as unknown as Element["scrollIntoView"];
    });

    afterEach(() => {
      Element.prototype.scrollIntoView = originalScrollIntoView;
      window.history.replaceState(null, "", window.location.pathname);
    });

    it.each([["active"], ["past_due"]])(
      "for %s, wraps a Change plan button that opens the portal in #choose-plan",
      async (status) => {
        api.getPlan.mockResolvedValue({ ...PLAN, status });
        api.fetchAPI.mockReturnValue(new Promise(() => {}));
        renderAccount();
        const button = await screen.findByRole("button", { name: "Change plan" });
        expect(button.closest("#choose-plan")).not.toBeNull();
        expect(screen.queryByTestId("plan-picker")).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Manage subscription" })).not.toBeInTheDocument();

        fireEvent.click(button);
        expect(api.fetchAPI).toHaveBeenCalledWith("/subscriptions/portal", { method: "POST" });
      },
    );

    it.each([["trialing"], ["trial_expired"]])("for %s, shows the plan picker with the trial tier", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      const picker = await screen.findByTestId("plan-picker");
      expect(picker).toHaveAttribute("data-current-tier", "growth");
      expect(screen.queryByRole("button", { name: "Change plan" })).not.toBeInTheDocument();
    });

    it.each([
      ["trialing", "false"],
      ["trial_expired", "true"],
    ])("for %s, tells the plan picker whether the trial ended", async (status, ended) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      const picker = await screen.findByTestId("plan-picker");
      expect(picker).toHaveAttribute("data-trial-ended", ended);
    });

    it("shows the trial badge with the days left", async () => {
      const end = new Date(Date.now() + 5 * 24 * 60 * 60 * 1000 - 60_000).toISOString();
      api.getPlan.mockResolvedValue({ ...PLAN, status: "trialing", billing_cycle_end: end });
      renderAccount();
      await screen.findByText("Growth");
      expect(screen.getByText("Trial").parentElement).toHaveTextContent("Trial, 5 days left");
    });

    it("shows the Active badge for an active plan", async () => {
      api.getPlan.mockResolvedValue(PLAN);
      renderAccount();
      await screen.findByText("Growth");
      expect(screen.getByText("Active").closest("[data-family]")).toHaveAttribute("data-family", "done");
    });

    it("for a cancelled plan, shows the plan picker with no current trial", async () => {
      api.getPlan.mockResolvedValue({ ...PLAN, status: "canceled" });
      renderAccount();
      const picker = await screen.findByTestId("plan-picker");
      expect(picker).toHaveAttribute("data-current-tier", "none");
      expect(screen.queryByRole("button", { name: "Change plan" })).not.toBeInTheDocument();
    });

    it.each([["active"], ["past_due"], ["trialing"], ["trial_expired"], ["canceled"]])(
      "renders #choose-plan for status %s",
      async (status) => {
        api.getPlan.mockResolvedValue({ ...PLAN, status });
        const { container } = renderAccount();
        await screen.findByText("Growth");
        expect(container.querySelectorAll("#choose-plan")).toHaveLength(1);
      },
    );

    it("scrolls to #choose-plan once the plan loads when it is the URL hash", async () => {
      window.history.replaceState(null, "", "/account#choose-plan");
      renderAccount();
      await screen.findByRole("button", { name: "Change plan" });
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
      expect(scrollIntoView.mock.contexts[0]).toHaveAttribute("id", "choose-plan");
    });

    it("scrolls to #choose-plan once it renders after a failed plan load is retried", async () => {
      window.history.replaceState(null, "", "/account#choose-plan");
      api.getPlan.mockRejectedValueOnce(new Error("Subscription not found."));
      renderAccount();
      await screen.findByText("We could not load your plan.");
      expect(scrollIntoView).not.toHaveBeenCalled();

      api.getPlan.mockResolvedValueOnce(PLAN);
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await screen.findByRole("button", { name: "Change plan" });
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
    });

    it("keeps the target clear of the fixed mobile top bar", async () => {
      renderAccount();
      const button = await screen.findByRole("button", { name: "Change plan" });
      const target = button.closest("#choose-plan")!;
      expect(target.className).toContain("scroll-mt-16");
      expect(target.className).toContain("md:scroll-mt-0");
    });

    it("does not scroll when the URL has no #choose-plan hash", async () => {
      renderAccount();
      await screen.findByRole("button", { name: "Change plan" });
      expect(scrollIntoView).not.toHaveBeenCalled();
    });
  });

  describe("Your data", () => {
    afterEach(() => {
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    function stubAnchorClick() {
      const clicked: { href: string; download: string }[] = [];
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
        clicked.push({ href: this.getAttribute("href") ?? "", download: this.download });
      });
      return clicked;
    }

    it("shows the export section", async () => {
      renderAccount();
      expect(await screen.findByRole("heading", { name: "Your data" })).toBeInTheDocument();
      expect(screen.getByText(EXPORT_DESCRIPTION)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Export my data" })).toBeEnabled();
    });

    it("downloads the blob under the UTC file name, says so, and revokes the URL after a delay", async () => {
      const blob = new Blob(["{}"], { type: "application/json" });
      api.exportData.mockResolvedValue(blob);
      const clicked = stubAnchorClick();
      renderAccount();
      const button = await screen.findByRole("button", { name: "Export my data" });
      // Fake timers only from here, so the queries above can still wait.
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
      fireEvent.click(button);
      await act(async () => {
        await Promise.resolve();
      });
      expect(screen.getByRole("status")).toHaveTextContent("Your download has started.");
      expect(api.exportData).toHaveBeenCalledTimes(1);
      expect(createObjectUrl).toHaveBeenCalledWith(blob);
      expect(clicked).toEqual([{ href: "blob:export-1", download: exportFileName() }]);
      expect(document.querySelector("a[download]")).toBeNull();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();

      expect(revokeObjectUrl).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(EXPORT_REVOKE_DELAY_MS - 1);
      });
      expect(revokeObjectUrl).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(revokeObjectUrl).toHaveBeenCalledWith("blob:export-1");
    });

    it("reads Preparing..., is disabled and aria-busy while busy", async () => {
      let resolve: (v: Blob) => void = () => {};
      api.exportData.mockReturnValue(new Promise<Blob>((r) => (resolve = r)));
      stubAnchorClick();
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Export my data" }));
      const busy = await screen.findByRole("button", { name: "Preparing..." });
      expect(busy).toBeDisabled();
      expect(busy).toHaveAttribute("aria-busy", "true");
      resolve(new Blob(["{}"]));
      const idle = await screen.findByRole("button", { name: "Export my data" });
      expect(idle).toBeEnabled();
      expect(idle).toHaveAttribute("aria-busy", "false");
    });

    it("sends one request when the handler runs twice before a re-render", async () => {
      let resolve: (v: Blob) => void = () => {};
      api.exportData.mockReturnValue(new Promise<Blob>((r) => (resolve = r)));
      stubAnchorClick();
      renderAccount();
      const button = await screen.findByRole("button", { name: "Export my data" });
      // Both clicks land in one act, so the button is not yet disabled for the
      // second: only the in-flight ref can stop it.
      act(() => {
        button.click();
        button.click();
      });
      expect(api.exportData).toHaveBeenCalledTimes(1);
      resolve(new Blob(["{}"]));
      expect(await screen.findByRole("button", { name: "Export my data" })).toBeEnabled();
    });

    it("sends an expired session to log in", async () => {
      const { APIError } = await import("@/lib/api");
      api.exportData.mockRejectedValue(new APIError("Session expired.", "INVALID_TOKEN", 401));
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Export my data" }));
      await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login"));
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(createObjectUrl).not.toHaveBeenCalled();
    });

    it("shows the rate limit message on 429", async () => {
      const { APIError } = await import("@/lib/api");
      api.exportData.mockRejectedValue(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Export my data" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Too many exports. Try again in an hour.");
      expect(createObjectUrl).not.toHaveBeenCalled();
    });

    it.each([
      ["a 5xx", 502, "UNKNOWN_ERROR"],
      ["a non-JSON response", 200, "UNEXPECTED_CONTENT_TYPE"],
      ["a body read failure", 0, "NETWORK_ERROR"],
    ])("shows the failure message and saves nothing on %s", async (_label, status, code) => {
      const { APIError } = await import("@/lib/api");
      api.exportData.mockRejectedValue(new APIError("We could not prepare your export. Try again.", code, status));
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Export my data" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("We could not prepare your export. Try again.");
      expect(createObjectUrl).not.toHaveBeenCalled();
      expect(screen.getByRole("status")).toHaveTextContent("");
      expect(screen.getByRole("button", { name: "Export my data" })).toBeEnabled();
    });

    it("names the file with the UTC date", () => {
      expect(exportFileName(new Date(Date.UTC(2026, 0, 5, 23, 59)))).toBe("personnapress-export-2026-01-05.json");
      // 23:30 in New York is already the next day in UTC.
      expect(exportFileName(new Date("2026-01-05T23:30:00-05:00"))).toBe("personnapress-export-2026-01-06.json");
    });
  });
});
