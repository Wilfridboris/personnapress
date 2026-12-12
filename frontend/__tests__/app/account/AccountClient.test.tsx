import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useUIStore } from "@/lib/stores/useUIStore";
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
  default: ({ href, children, className, ...rest }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className} {...rest}>
      {children}
    </a>
  ),
}));

const api = vi.hoisted(() => ({
  getPlan: vi.fn(),
  getMe: vi.fn(),
  deleteAccount: vi.fn(),
  changePassword: vi.fn(),
  exportData: vi.fn(),
  fetchAPI: vi.fn(),
  clippingUsage: vi.fn(),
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
    fetchAPI: (path: string, ...rest: unknown[]) =>
      path === "/clipping/usage" ? api.clippingUsage() : api.fetchAPI(path, ...rest),
    subscriptionsApi: { getMe: api.getPlan },
    accountApi: {
      getMe: api.getMe,
      deleteAccount: api.deleteAccount,
      changePassword: api.changePassword,
      exportData: api.exportData,
    },
  };
});

const mockLogout = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({ logout: mockLogout }));

vi.mock("@/app/(app)/account/PlanPickerClient", () => ({
  PlanPickerClient: ({ currentTier, trialEnded }: { currentTier: string | null; trialEnded?: boolean }) => (
    <section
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

const CLIPPING = {
  plan: "growth",
  plan_label: "Growth",
  month: "2026-12-01",
  resets_on: "2027-01-01",
  max_recording_seconds: 7200,
  near_limit_share: 0.8,
  transcription: { limit_seconds: 18000, used_seconds: 1500, reserved_seconds: 300, remaining_seconds: 16200 },
  suggestions: { limit_runs: 20, used_runs: 4, remaining_runs: 16 },
  clients: [],
  upgrade_url: "/account#choose-plan",
};

async function openDeleteDialog() {
  const trigger = await screen.findByRole("button", { name: "Delete account" });
  await waitFor(() => expect(trigger).toBeEnabled());
  fireEvent.click(trigger);
  return screen.getByRole("dialog");
}

function confirmButton() {
  const dialog = screen.getByRole("dialog");
  // The confirm Button renders its label and loading layers; one is aria-hidden.
  return within(dialog).getByRole("button", { name: /^(Delete account|Deleting)$/ }) as HTMLButtonElement;
}

function typeEmail(value: string) {
  fireEvent.change(within(screen.getByRole("dialog")).getByLabelText("Type your email to confirm"), {
    target: { value },
  });
}

function usageValue(label: string): string {
  const term = screen.getByText(label, { selector: "dt" });
  return term.nextElementSibling?.textContent ?? "";
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getPlan.mockResolvedValue(PLAN);
  api.getMe.mockResolvedValue({ email: "Owner@Example.com", has_password: true });
  api.clippingUsage.mockResolvedValue(CLIPPING);
  useUIStore.setState({ toasts: [] });
});

describe("AccountClient", () => {
  it("shows Profile, Plan and usage, and Billing in that order, each an H2 on its anchor", async () => {
    const { container } = renderAccount();
    await screen.findByText("Growth");
    expect(screen.getByRole("heading", { level: 1, name: "Account" })).toBeInTheDocument();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual(["Profile", "Plan and usage", "Billing"]);
    const ids = Array.from(container.querySelectorAll("section[id]")).map((s) => s.id);
    expect(ids).toEqual(["profile", "choose-plan", "billing"]);
    for (const id of ids) {
      const section = container.querySelector(`#${id}`)!;
      expect(section.className).toContain("scroll-mt-16");
      expect(section.className).toContain("md:scroll-mt-0");
    }
  });

  describe("Profile", () => {
    it("shows the email as display only", async () => {
      renderAccount();
      const email = await screen.findByText("Owner@Example.com");
      expect(email.tagName).toBe("DD");
      expect(screen.queryByRole("textbox", { name: /email/i })).not.toBeInTheDocument();
    });

    it("shows the change password form for an account with a password", async () => {
      renderAccount();
      expect(await screen.findByLabelText("Current password")).toHaveAttribute("type", "password");
      expect(screen.getByLabelText("New password")).toHaveAccessibleDescription("At least 8 characters.");
      expect(screen.getByLabelText("Confirm new password")).toBeInTheDocument();
      expect(screen.queryByText("You sign in with Google.")).not.toBeInTheDocument();
    });

    it("replaces the form with a sentence for a Google-only account", async () => {
      api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
      renderAccount();
      expect(await screen.findByText(/You sign in with Google\./)).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Set a password" })).toHaveAttribute("href", "/forgot-password");
      expect(screen.queryByLabelText("Current password")).not.toBeInTheDocument();
    });

    it("shows an error with Try again when the account fails to load", async () => {
      api.getMe.mockRejectedValueOnce(new Error("boom"));
      renderAccount();
      expect(await screen.findByText("We could not load your account.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Delete account" })).toBeDisabled();
      api.getMe.mockResolvedValueOnce({ email: "owner@example.com", has_password: true });
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByText("owner@example.com")).toBeInTheDocument();
    });

    it("logs out", async () => {
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
      expect(mockLogout).toHaveBeenCalled();
    });
  });

  describe("Change password", () => {
    async function fill(current: string, next: string, confirm: string) {
      fireEvent.change(await screen.findByLabelText("Current password"), { target: { value: current } });
      fireEvent.change(screen.getByLabelText("New password"), { target: { value: next } });
      fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
      fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    }

    it("changes the password, shows the toast and clears the fields", async () => {
      api.changePassword.mockResolvedValue({ message: "Password changed." });
      renderAccount();
      await fill("old-password", "new-password", "new-password");
      await waitFor(() => expect(api.changePassword).toHaveBeenCalledWith("old-password", "new-password"));
      await waitFor(() =>
        expect(useUIStore.getState().toasts.map((t) => [t.message, t.type])).toEqual([["Password changed.", "success"]]),
      );
      expect(screen.getByLabelText("Current password")).toHaveValue("");
      expect(screen.getByLabelText("New password")).toHaveValue("");
      expect(screen.getByLabelText("Confirm new password")).toHaveValue("");
    });

    it.each([
      ["", "new-password", "new-password", "Current password", "Enter your current password."],
      ["old-password", "short", "short", "New password", "At least 8 characters."],
      ["old-password", "new-password", "other-password", "Confirm new password", "The passwords do not match."],
    ])("refuses %s / %s / %s before sending", async (current, next, confirm, field, message) => {
      renderAccount();
      await fill(current, next, confirm);
      const input = screen.getByLabelText(field);
      expect(input).toHaveAttribute("aria-invalid", "true");
      expect(input).toHaveAccessibleDescription(expect.stringContaining(message));
      expect(input).toHaveFocus();
      expect(api.changePassword).not.toHaveBeenCalled();
    });

    it("puts a wrong current password on its field", async () => {
      const { APIError } = await import("@/lib/api");
      api.changePassword.mockRejectedValue(
        new APIError("The current password is not right.", "CURRENT_PASSWORD_INCORRECT", 400),
      );
      renderAccount();
      await fill("wrong-password", "new-password", "new-password");
      const current = screen.getByLabelText("Current password");
      await waitFor(() => expect(current).toHaveAttribute("aria-invalid", "true"));
      expect(current).toHaveAccessibleDescription("The current password is not right.");
      expect(useUIStore.getState().toasts).toEqual([]);
    });

    it("puts an unchanged password on the new password field", async () => {
      const { APIError } = await import("@/lib/api");
      api.changePassword.mockRejectedValue(
        new APIError("Choose a password that is different from your current one.", "PASSWORD_UNCHANGED", 400),
      );
      renderAccount();
      await fill("same-password", "same-password", "same-password");
      const next = screen.getByLabelText("New password");
      await waitFor(() => expect(next).toHaveAttribute("aria-invalid", "true"));
      expect(next).toHaveAccessibleDescription(expect.stringContaining("Choose a password that is different from your current one."));
    });

    it.each([
      [429, "RATE_LIMIT_EXCEEDED", "Too many requests", "Too many attempts. Wait a minute and try again."],
      [
        400,
        "PASSWORD_NOT_SET",
        "This account signs in with Google. Use Forgot password on the sign-in page to set one.",
        "This account signs in with Google. Use Forgot password on the sign-in page to set one.",
      ],
      [500, "UNKNOWN_ERROR", "Internal error", "The password was not changed. Try again."],
    ])("shows a %s %s in an alert", async (status, code, serverMessage, shown) => {
      const { APIError } = await import("@/lib/api");
      api.changePassword.mockRejectedValue(new APIError(serverMessage, code, status));
      renderAccount();
      await fill("old-password", "new-password", "new-password");
      expect(await screen.findByRole("alert")).toHaveTextContent(shown);
    });
  });

  describe("Plan and usage", () => {
    it("shows the plan, its badge, the renewal date and every allowance", async () => {
      renderAccount();
      expect(await screen.findByText("Growth")).toBeInTheDocument();
      expect(screen.getByText("Active").closest("[data-family]")).toHaveAttribute("data-family", "done");
      expect(screen.getByText("Renews 31 Dec 2026")).toBeInTheDocument();
      expect(usageValue("Campaigns")).toBe("3 of 30");
      expect(usageValue("Clients")).toBe("1 of 5");
      expect(usageValue("Image generations")).toBe("2 of 30");
      expect(usageValue("Week plans")).toBe("0 of 4");
      await waitFor(() => expect(usageValue("Clipping transcription minutes")).toBe("30 of 300"));
      expect(usageValue("Clip suggestion runs")).toBe("4 of 20");
    });

    it("says Unlimited for unlimited allowances", async () => {
      api.getPlan.mockResolvedValue({ ...PLAN, plan_tier: "agency", plan_limits: { ...PLAN.plan_limits, campaigns: 999_999 } });
      api.clippingUsage.mockResolvedValue({
        ...CLIPPING,
        transcription: { ...CLIPPING.transcription, limit_seconds: null },
        suggestions: { ...CLIPPING.suggestions, limit_runs: null },
      });
      renderAccount();
      await screen.findByText("Agency");
      expect(usageValue("Campaigns")).toBe("Unlimited");
      await waitFor(() => expect(usageValue("Clipping transcription minutes")).toBe("Unlimited"));
      expect(usageValue("Clip suggestion runs")).toBe("Unlimited");
    });

    it("says the clipping rows are not available when that request fails", async () => {
      api.clippingUsage.mockRejectedValue(new Error("boom"));
      renderAccount();
      await screen.findByText("Growth");
      await waitFor(() => expect(usageValue("Clipping transcription minutes")).toBe("Not available right now."));
      expect(usageValue("Clip suggestion runs")).toBe("Not available right now.");
      expect(usageValue("Campaigns")).toBe("3 of 30");
    });

    it.each([["past_due"], ["unpaid"]])("for %s, says since when payment is due, never Renews", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status, billing_cycle_end: "2027-02-03T00:00:00" });
      renderAccount();
      expect(await screen.findByText("Payment due since 3 Feb 2027")).toBeInTheDocument();
      expect(screen.queryByText(/Renews/)).not.toBeInTheDocument();
    });

    it("shows the trial end date for a trial", async () => {
      api.getPlan.mockResolvedValue({ ...PLAN, status: "trialing", billing_cycle_end: "2027-02-03T00:00:00" });
      renderAccount();
      expect(await screen.findByText("Trial ends 3 Feb 2027")).toBeInTheDocument();
    });

    it("shows the trial badge with the days left", async () => {
      const end = new Date(Date.now() + 5 * 24 * 60 * 60 * 1000 - 60_000).toISOString();
      api.getPlan.mockResolvedValue({ ...PLAN, status: "trialing", billing_cycle_end: end });
      renderAccount();
      await screen.findByText("Growth");
      expect(screen.getByText("Trial").parentElement).toHaveTextContent("Trial, 5 days left");
    });

    it("shows Payment due for an unpaid plan", async () => {
      api.getPlan.mockResolvedValue({ ...PLAN, status: "unpaid" });
      renderAccount();
      await screen.findByText("Growth");
      expect(screen.getByText("Payment due")).toBeInTheDocument();
    });

    it.each([[""], ["not a date"], [undefined]])("hides the date line for billing_cycle_end %s", async (end) => {
      api.getPlan.mockResolvedValue({ ...PLAN, billing_cycle_end: end });
      renderAccount();
      expect(await screen.findByText("Growth")).toBeInTheDocument();
      expect(screen.queryByText(/Renews/)).not.toBeInTheDocument();
    });

    it("shows an error with Try again when the plan fails, and the rest still works", async () => {
      api.getPlan.mockRejectedValueOnce(new Error("Subscription not found."));
      renderAccount();
      expect(await screen.findByText("We could not load your plan.")).toBeInTheDocument();
      expect(mockReplace).not.toHaveBeenCalled();
      expect(mockPush).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      expect(mockLogout).toHaveBeenCalled();
      await openDeleteDialog();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      api.getPlan.mockResolvedValueOnce(PLAN);
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByText("Growth")).toBeInTheDocument();
    });

    it.each([["active"], ["past_due"]])("for %s, offers Change plan that opens the portal", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      api.fetchAPI.mockReturnValue(new Promise(() => {}));
      renderAccount();
      const button = await screen.findByRole("button", { name: "Change plan" });
      expect(button.closest("#choose-plan")).not.toBeNull();
      expect(screen.queryByTestId("plan-picker")).not.toBeInTheDocument();
      fireEvent.click(button);
      expect(api.fetchAPI).toHaveBeenCalledWith("/subscriptions/portal", { method: "POST" });
    });

    it.each([
      ["trialing", "growth", "false"],
      ["trial_expired", "growth", "true"],
      ["canceled", "none", "false"],
      ["incomplete", "none", "false"],
      ["incomplete_expired", "none", "false"],
      ["paused", "none", "false"],
    ])("for %s, shows the plan picker", async (status, tier, ended) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      const picker = await screen.findByTestId("plan-picker");
      expect(picker.closest("#choose-plan")).not.toBeNull();
      expect(picker).toHaveAttribute("data-current-tier", tier);
      expect(picker).toHaveAttribute("data-trial-ended", ended);
      expect(screen.queryByRole("button", { name: "Change plan" })).not.toBeInTheDocument();
    });
  });

  describe("Billing", () => {
    it.each([["active"], ["past_due"], ["unpaid"], ["canceled"], ["incomplete"], ["incomplete_expired"], ["paused"]])(
      "for %s, Manage billing opens the Stripe portal",
      async (status) => {
        api.getPlan.mockResolvedValue({ ...PLAN, status });
        api.fetchAPI.mockReturnValue(new Promise(() => {}));
        renderAccount();
        const button = await screen.findByRole("button", { name: "Manage billing" });
        expect(button.closest("#billing")).not.toBeNull();
        fireEvent.click(button);
        expect(api.fetchAPI).toHaveBeenCalledWith("/subscriptions/portal", { method: "POST" });
        await waitFor(() => expect(button).toHaveAttribute("aria-busy", "true"));
      },
    );

    it("shows a danger alert when the portal does not open", async () => {
      api.fetchAPI.mockRejectedValue(new Error("boom"));
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Manage billing" }));
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("The billing page did not open. Try again.");
      expect(alert.closest("#billing")).not.toBeNull();
      expect(screen.getByRole("button", { name: "Manage billing" })).not.toHaveAttribute("aria-busy", "true");
    });

    it.each([["trialing"], ["trial_expired"]])("for %s, says there is no billing yet with See plans", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      expect(
        await screen.findByText("No billing yet. You add a payment method when you choose a plan."),
      ).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
      expect(screen.queryByRole("button", { name: "Manage billing" })).not.toBeInTheDocument();
    });

    it.each([
      ["trialing"],
      ["trial_expired"],
      ["active"],
      ["past_due"],
      ["unpaid"],
      ["canceled"],
      ["incomplete"],
      ["incomplete_expired"],
      ["paused"],
    ])("for %s, the plan section and Billing each offer a way forward", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      await screen.findByText("Growth");
      const plan = document.getElementById("choose-plan")!;
      const billing = document.getElementById("billing")!;
      const planWay =
        within(plan).queryByTestId("plan-picker") ?? within(plan).queryByRole("button", { name: "Change plan" });
      const billingWay =
        within(billing).queryByRole("button", { name: "Manage billing" }) ??
        within(billing).queryByRole("link", { name: "See plans" });
      expect(planWay).not.toBeNull();
      expect(billingWay).not.toBeNull();
    });

    it("still offers Manage billing when the plan fails to load", async () => {
      api.getPlan.mockRejectedValue(new Error("boom"));
      renderAccount();
      await screen.findByText("We could not load your plan.");
      expect(screen.getByRole("button", { name: "Manage billing" })).toBeInTheDocument();
    });
  });

  describe("Section links", () => {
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

    it.each([
      ["profile", "Profile"],
      ["choose-plan", "Plan and usage"],
      ["billing", "Billing"],
    ])("scrolls to #%s after load and focuses its H2", async (id, title) => {
      window.history.replaceState(null, "", `/account#${id}`);
      renderAccount();
      await screen.findByText("Growth");
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
      expect(scrollIntoView.mock.contexts[0]).toHaveAttribute("id", id);
      expect(screen.getByRole("heading", { level: 2, name: title })).toHaveFocus();
    });

    it.each([["choose-plan"], ["billing"]])(
      "scrolls to #%s and focuses its H2 when the plan fails to load",
      async (id) => {
        window.history.replaceState(null, "", `/account#${id}`);
        api.getPlan.mockRejectedValueOnce(new Error("Subscription not found."));
        renderAccount();
        await screen.findByText("We could not load your plan.");
        await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
        expect(scrollIntoView.mock.contexts[0]).toHaveAttribute("id", id);
        expect(document.getElementById(`${id}-heading`)).toHaveFocus();
      },
    );

    it("waits for the plan request to settle before scrolling to #choose-plan", async () => {
      window.history.replaceState(null, "", "/account#choose-plan");
      let resolve: (v: unknown) => void = () => {};
      api.getPlan.mockReturnValue(new Promise((r) => (resolve = r)));
      renderAccount();
      await screen.findByText("Owner@Example.com");
      expect(scrollIntoView).not.toHaveBeenCalled();
      resolve(PLAN);
      await screen.findByText("Growth");
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
    });

    it("See plans in Billing moves to Plan and usage and focuses its H2", async () => {
      api.getPlan.mockResolvedValue({ ...PLAN, status: "trialing" });
      renderAccount();
      fireEvent.click(await screen.findByRole("link", { name: "See plans" }));
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
      expect(scrollIntoView.mock.contexts[0]).toHaveAttribute("id", "choose-plan");
      expect(screen.getByRole("heading", { level: 2, name: "Plan and usage" })).toHaveFocus();
      expect(window.location.hash).toBe("#choose-plan");
    });

    it("scrolls again when the hash changes to another section", async () => {
      window.history.replaceState(null, "", "/account#profile");
      renderAccount();
      await screen.findByText("Growth");
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
      act(() => {
        window.history.replaceState(null, "", "/account#billing");
        window.dispatchEvent(new HashChangeEvent("hashchange"));
      });
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(2));
      expect(scrollIntoView.mock.contexts[1]).toHaveAttribute("id", "billing");
    });

    it("does not scroll without a section hash", async () => {
      window.history.replaceState(null, "", "/account#other");
      renderAccount();
      await screen.findByRole("button", { name: "Change plan" });
      expect(scrollIntoView).not.toHaveBeenCalled();
    });
  });

  describe("Delete account", () => {
    it.each([["trialing"], ["trial_expired"], ["incomplete"]])(
      "for %s, leaves out the Stripe line (no paid plan)",
      async (status) => {
        api.getPlan.mockResolvedValue({ ...PLAN, status });
        renderAccount();
        await screen.findByText("Growth");
        const dialog = await openDeleteDialog();
        expect(within(dialog).getByText("Every Client, Campaign and connection")).toBeInTheDocument();
        expect(within(dialog).queryByText("Your plan is canceled in Stripe")).not.toBeInTheDocument();
      },
    );

    it.each([["past_due"], ["unpaid"], ["canceled"]])("for %s, includes the Stripe line", async (status) => {
      api.getPlan.mockResolvedValue({ ...PLAN, status });
      renderAccount();
      await screen.findByText("Growth");
      const dialog = await openDeleteDialog();
      expect(within(dialog).getByText("Your plan is canceled in Stripe")).toBeInTheDocument();
    });

    it("confirms with Enter once allowed, and not before", async () => {
      api.deleteAccount.mockResolvedValue({ redirect_url: "/login?deleted=1" });
      renderAccount();
      await openDeleteDialog();
      const password = screen.getByLabelText("Password");
      fireEvent.change(password, { target: { value: "secret-pass" } });
      fireEvent.submit(password.closest("form")!);
      expect(api.deleteAccount).not.toHaveBeenCalled();
      typeEmail("owner@example.com");
      fireEvent.submit(password.closest("form")!);
      fireEvent.submit(password.closest("form")!);
      await waitFor(() => expect(api.deleteAccount).toHaveBeenCalledTimes(1));
      expect(api.deleteAccount).toHaveBeenCalledWith("Owner@Example.com", "secret-pass");
    });

    it("lists the consequences, says it cannot be undone and focuses Cancel", async () => {
      renderAccount();
      await screen.findByText("Growth");
      const dialog = await openDeleteDialog();
      expect(within(dialog).getByRole("heading", { name: "Delete your account?" })).toBeInTheDocument();
      expect(within(dialog).getByText("Every Client, Campaign and connection")).toBeInTheDocument();
      expect(within(dialog).getByText("Your plan is canceled in Stripe")).toBeInTheDocument();
      expect(within(dialog).getByText("This cannot be undone.")).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    });

    it("keeps Delete disabled until the account email is typed and the password given", async () => {
      renderAccount();
      await openDeleteDialog();
      expect(confirmButton()).toBeDisabled();
      typeEmail("owner@example");
      expect(confirmButton()).toBeDisabled();
      // Any case, surrounding spaces ignored.
      typeEmail(" OWNER@example.COM ");
      expect(confirmButton()).toBeDisabled();
      fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pass" } });
      expect(confirmButton()).toBeEnabled();
    });

    it("hides the password field for a Google-only account and sends no password", async () => {
      api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
      api.deleteAccount.mockResolvedValue({ redirect_url: "/login?deleted=1" });
      renderAccount();
      await openDeleteDialog();
      expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
      typeEmail("owner@example.com");
      fireEvent.click(confirmButton());
      await waitFor(() => expect(api.deleteAccount).toHaveBeenCalledWith("owner@example.com", null));
    });

    it("deletes, clears the cache and goes to the login notice", async () => {
      let resolve: (v: unknown) => void = () => {};
      api.deleteAccount.mockReturnValue(new Promise((r) => (resolve = r)));
      renderAccount();
      await openDeleteDialog();
      typeEmail("Owner@Example.com");
      fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pass" } });
      const order: string[] = [];
      const clear = vi.spyOn(queryClient, "clear").mockImplementation(() => {
        order.push("clear");
      });
      mockReplace.mockImplementation(() => order.push("replace"));
      fireEvent.click(confirmButton());

      await waitFor(() => expect(confirmButton()).toHaveAccessibleName("Deleting"));
      expect(confirmButton()).toHaveAttribute("aria-busy", "true");
      expect(api.deleteAccount).toHaveBeenCalledWith("Owner@Example.com", "secret-pass");

      resolve({ redirect_url: "/login?deleted=1" });
      await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login?deleted=1"));
      expect(clear).toHaveBeenCalled();
      expect(order).toEqual(["replace", "clear"]);
    });

    it("sends one request when confirm is clicked twice", async () => {
      let resolve: (v: unknown) => void = () => {};
      api.deleteAccount.mockReturnValue(new Promise((r) => (resolve = r)));
      renderAccount();
      await openDeleteDialog();
      typeEmail("Owner@Example.com");
      fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-pass" } });
      act(() => {
        confirmButton().click();
        confirmButton().click();
      });
      expect(api.deleteAccount).toHaveBeenCalledTimes(1);
      resolve({ redirect_url: "/login?deleted=1" });
      await waitFor(() => expect(mockReplace).toHaveBeenCalledTimes(1));
    });

    it.each([
      [400, "The email or password does not match this account."],
      [502, "We could not cancel your subscription, so nothing was deleted. Try again or contact support."],
    ])("shows the %s error inline in the dialog", async (status, message) => {
      const { APIError } = await import("@/lib/api");
      api.deleteAccount.mockRejectedValue(new APIError(message, "X", status));
      renderAccount();
      await openDeleteDialog();
      typeEmail("Owner@Example.com");
      fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
      fireEvent.click(confirmButton());
      const alert = await within(screen.getByRole("dialog")).findByRole("alert");
      expect(alert).toHaveTextContent(message);
      expect(mockReplace).not.toHaveBeenCalled();
      expect(confirmButton()).toHaveAccessibleName("Delete account");
    });

    it("shows the rate limit copy on 429", async () => {
      const { APIError } = await import("@/lib/api");
      api.deleteAccount.mockRejectedValue(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
      renderAccount();
      await openDeleteDialog();
      typeEmail("Owner@Example.com");
      fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
      fireEvent.click(confirmButton());
      expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent(
        "Too many attempts. Wait a minute and try again.",
      );
    });

    it("ignores an unsafe redirect from the server", async () => {
      api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
      api.deleteAccount.mockResolvedValue({ redirect_url: "https://evil.example/login" });
      renderAccount();
      await openDeleteDialog();
      typeEmail("owner@example.com");
      fireEvent.click(confirmButton());
      await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login?deleted=1"));
    });

    it("includes the note about posts already published", async () => {
      expect(DELETE_ACCOUNT_DESCRIPTION).toContain("Posts already published on other platforms stay there.");
      renderAccount();
      expect(await screen.findByText(DELETE_ACCOUNT_DESCRIPTION)).toBeInTheDocument();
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
      expect(await screen.findByRole("heading", { name: "Export data" })).toBeInTheDocument();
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

    it("reads Preparing and is aria-busy while busy", async () => {
      let resolve: (v: Blob) => void = () => {};
      api.exportData.mockReturnValue(new Promise<Blob>((r) => (resolve = r)));
      stubAnchorClick();
      renderAccount();
      fireEvent.click(await screen.findByRole("button", { name: "Export my data" }));
      const busy = await screen.findByRole("button", { name: "Preparing" });
      expect(busy).toHaveAttribute("aria-busy", "true");
      expect(busy).toHaveAttribute("aria-disabled", "true");
      resolve(new Blob(["{}"]));
      const idle = await screen.findByRole("button", { name: "Export my data" });
      expect(idle).toBeEnabled();
      expect(idle).not.toHaveAttribute("aria-busy", "true");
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
