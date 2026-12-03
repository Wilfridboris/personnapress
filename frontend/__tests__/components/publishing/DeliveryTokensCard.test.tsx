import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { DeliveryTokensCard } from "@/components/publishing/DeliveryTokensCard";
import type { DeliveryToken } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  deliveryTokensApi: {
    list: vi.fn(),
    create: vi.fn(),
    revoke: vi.fn(),
  },
}));

const { deliveryTokensApi } = await import("@/lib/api");

const activeToken: DeliveryToken = {
  id: "t1",
  name: "Production website",
  token_prefix: "ppd_abc",
  scope: "read",
  created_at: "2026-01-01T00:00:00Z",
  last_used_at: null,
  revoked: false,
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <h1>Acme</h1>
      <DeliveryTokensCard clientId="client-1" />
    </QueryClientProvider>
  );
}

function topDialog(): HTMLElement {
  const dialogs = screen.getAllByRole("dialog");
  return dialogs[dialogs.length - 1];
}

/** Creates a token and leaves the reveal dialog open. */
async function revealToken() {
  vi.mocked(deliveryTokensApi.create).mockResolvedValue({
    id: "t2",
    name: "Staging",
    token_prefix: "ppd_xyz",
    scope: "read",
    created_at: "2026-01-02T00:00:00Z",
    token: "ppd_xyz_secret_value",
  });
  renderCard();
  const newToken = await screen.findByRole("button", { name: "New Token" });
  newToken.focus();
  fireEvent.click(newToken);
  fireEvent.change(screen.getByLabelText("Token name"), { target: { value: "Staging" } });
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Create" }));
  await screen.findByText("ppd_xyz_secret_value");
  return newToken;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(deliveryTokensApi.list).mockResolvedValue({ items: [] });
});

describe("DeliveryTokensCard reveal dialog (Kit 4.4)", () => {
  it("asks before closing with Esc when the token was not copied; Cancel keeps the token", async () => {
    await revealToken();
    fireEvent.keyDown(document, { key: "Escape" });

    const confirm = topDialog();
    expect(within(confirm).getByRole("heading", { name: "Close without copying the token?" })).toBeInTheDocument();
    expect(within(confirm).getByText("You will not be able to see this token again.")).toBeInTheDocument();
    expect(within(confirm).getByRole("button", { name: "Close anyway" })).toHaveClass("bg-danger");
    expect(within(confirm).getByRole("button", { name: "Cancel" })).toHaveFocus();

    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(screen.getByText("ppd_xyz_secret_value")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
  });

  it("asks on Done too, and Close anyway closes both with focus on the opener", async () => {
    const newToken = await revealToken();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.getAllByRole("dialog")).toHaveLength(2);

    fireEvent.click(within(topDialog()).getByRole("button", { name: "Close anyway" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(newToken).toHaveFocus();
  });

  it("closes directly once the token is copied", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    await revealToken();
    fireEvent.click(screen.getByRole("button", { name: "Copy token" }));
    await screen.findByRole("button", { name: "Copied" });

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("titles dialogs in sentence case", async () => {
    await revealToken();
    expect(screen.getByRole("dialog")).toHaveAccessibleName("Token created");
  });

  it("describes write tokens as creating hidden articles", async () => {
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "New Token" }));
    expect(screen.getByRole("dialog")).toHaveAccessibleName("New delivery token");
    expect(screen.getByLabelText("Token name").id).not.toBe("delivery-token-name");
    expect(screen.getByText(/as hidden articles/)).toBeInTheDocument();
    expect(screen.queryByText(/drafts/)).not.toBeInTheDocument();
  });
});

describe("DeliveryTokensCard revoke dialog (Kit 4.4)", () => {
  it("cannot be dismissed while the revoke is running", async () => {
    vi.mocked(deliveryTokensApi.list).mockResolvedValue({ items: [activeToken] });
    let resolve!: () => void;
    vi.mocked(deliveryTokensApi.revoke).mockImplementation(() => new Promise<void>((r) => (resolve = r)));
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke token Production website" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke token" }));
    await screen.findByRole("button", { name: "Revoking" });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    resolve();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("is a danger dialog with stated consequences and focus on Cancel", async () => {
    vi.mocked(deliveryTokensApi.list).mockResolvedValue({ items: [activeToken] });
    renderCard();
    const trigger = await screen.findByRole("button", { name: "Revoke token Production website" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Revoke the token Production website?" })).toBeInTheDocument();
    expect(within(dialog).getByText("Any application using this token loses access immediately.")).toBeInTheDocument();
    const described = document.getElementById(dialog.getAttribute("aria-describedby")!)!;
    expect(described.lastElementChild).toHaveTextContent("This cannot be undone.");
    expect(within(dialog).getByRole("button", { name: "Revoke token" })).toHaveClass("bg-danger");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(trigger).toHaveFocus();
  });

  it("returns focus to New Token after the revoked row loses its button", async () => {
    vi.mocked(deliveryTokensApi.list)
      .mockResolvedValueOnce({ items: [activeToken] })
      .mockResolvedValue({ items: [{ ...activeToken, revoked: true }] });
    vi.mocked(deliveryTokensApi.revoke).mockResolvedValue(undefined);
    renderCard();
    const trigger = await screen.findByRole("button", { name: "Revoke token Production website" });
    trigger.focus();
    fireEvent.click(trigger);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke token" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await screen.findByText("revoked");
    expect(screen.queryByRole("button", { name: "Revoke token Production website" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New Token" })).toHaveFocus();
  });
});
