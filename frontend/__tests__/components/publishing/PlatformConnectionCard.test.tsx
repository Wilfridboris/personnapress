import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PlatformConnectionCard, PlatformConnectionCardSkeleton } from "@/components/publishing/PlatformConnectionCard";
import type { PlatformConnectionStatus } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  publishingApi: {
    createConnection: vi.fn(),
    deleteConnection: vi.fn(),
    getWebflowCollections: vi.fn(),
    getLinkedInOrganizations: vi.fn(),
    updateLinkedInTarget: vi.fn(),
  },
}));

const { publishingApi } = await import("@/lib/api");

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function renderCard(connection: PlatformConnectionStatus) {
  return render(
    <PlatformConnectionCard clientId="client-123" connection={connection} />,
    { wrapper }
  );
}

const notConnected: PlatformConnectionStatus = { platform: "wordpress", connected: false };
const connected: PlatformConnectionStatus = {
  platform: "wordpress",
  connected: true,
  account_identifier: "https://mysite.com",
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("PlatformConnectionCardSkeleton", () => {
  it("renders a card-shaped placeholder hidden from assistive tech", () => {
    const { container } = render(<PlatformConnectionCardSkeleton />);
    const card = container.querySelector('[data-skeleton="card"]');
    expect(card).toBeTruthy();
    expect(card).toHaveAttribute("aria-hidden", "true");
    expect(card!.querySelectorAll("div").length).toBeGreaterThan(3);
  });
});

describe("PlatformConnectionCard — not connected", () => {
  it("shows Not connected status", () => {
    renderCard(notConnected);
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("Connect button has descriptive aria-label", () => {
    renderCard(notConnected);
    expect(screen.getByRole("button", { name: "Connect WordPress" })).toBeInTheDocument();
  });

  it("clicking Connect shows type picker (not form directly)", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    expect(screen.getByText("Where is your WordPress site hosted?")).toBeInTheDocument();
    expect(screen.queryByLabelText("WordPress site URL")).not.toBeInTheDocument();
  });

  it("Cancel closes the type picker", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Where is your WordPress site hosted?")).not.toBeInTheDocument();
  });

  it("submitting form calls publishingApi.createConnection via self-hosted flow", async () => {
    vi.mocked(publishingApi.createConnection).mockResolvedValue({
      platform: "wordpress",
      connected: true,
      account_identifier: "https://mysite.com",
    });

    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));

    fireEvent.change(screen.getByLabelText("WordPress site URL"), {
      target: { value: "https://mysite.com" },
    });
    fireEvent.change(screen.getByLabelText("WordPress Username"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Application Password"), {
      target: { value: "pass pass pass" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() => {
      expect(publishingApi.createConnection).toHaveBeenCalledWith(
        "client-123",
        expect.objectContaining({ platform: "wordpress", site_url: "https://mysite.com" })
      );
    });
  });

  it("WordPress 400 error shows inline error message and keeps form open", async () => {
    vi.mocked(publishingApi.createConnection).mockRejectedValue(
      new Error("WordPress returned 401 — check your Application Password.")
    );

    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    fireEvent.change(screen.getByLabelText("WordPress site URL"), {
      target: { value: "https://mysite.com" },
    });
    fireEvent.change(screen.getByLabelText("WordPress Username"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Application Password"), {
      target: { value: "wrongpass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("WordPress site URL")).toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — connected", () => {
  it("shows Connected status with identifier", () => {
    renderCard(connected);
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("https://mysite.com")).toBeInTheDocument();
  });

  it("Disconnect button has descriptive aria-label", () => {
    renderCard(connected);
    expect(screen.getByRole("button", { name: "Disconnect WordPress" })).toBeInTheDocument();
  });

  it("clicking Disconnect opens confirmation dialog with role=dialog", () => {
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("returns focus to the card's Disconnect button when the dialog is closed with Esc (Kit 4.4)", () => {
    renderCard(connected);
    const trigger = screen.getByRole("button", { name: "Disconnect WordPress" });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("confirm Disconnect calls publishingApi.deleteConnection", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);

    renderCard(connected);
    // First click opens the dialog (card's Disconnect button)
    fireEvent.click(screen.getByText("Disconnect"));
    // Confirm inside dialog
    const dialog = screen.getByRole("dialog");
    fireEvent.click(dialog.querySelector("button[aria-label='Disconnect WordPress']")!);

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith("client-123", "wordpress");
    });
  });

  it("a successful disconnect closes the dialog", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(dialog.querySelector("button[aria-label='Disconnect WordPress']")!);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("closes without an error when the disconnect succeeds but the list refresh fails", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);
    const invalidate = vi
      .spyOn(QueryClient.prototype, "invalidateQueries")
      .mockRejectedValue(new Error("refetch failed"));
    try {
      renderCard(connected);
      fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
      fireEvent.click(
        screen.getByRole("dialog").querySelector("button[aria-label='Disconnect WordPress']")!,
      );

      await waitFor(() => {
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      });
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["platform-connections", "client-123"] });
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      invalidate.mockRestore();
    }
  });

  it("a failed disconnect keeps the dialog open with the API message", async () => {
    vi.mocked(publishingApi.deleteConnection).mockRejectedValue(
      new Error("The platform did not respond."),
    );
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(dialog.querySelector("button[aria-label='Disconnect WordPress']")!);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The platform did not respond.");
    expect(screen.getByRole("dialog")).toContainElement(alert);
  });

  it("a failed disconnect with no message shows the fallback and can be retried", async () => {
    vi.mocked(publishingApi.deleteConnection)
      .mockRejectedValueOnce("network down")
      .mockResolvedValueOnce(undefined);
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const confirm = () =>
      fireEvent.click(
        screen.getByRole("dialog").querySelector("button[aria-label='Disconnect WordPress']")!,
      );
    confirm();

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not disconnect. Try again.");

    confirm();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(publishingApi.deleteConnection).toHaveBeenCalledTimes(2);
  });

  it("reopening the dialog after a failure clears the old error", async () => {
    vi.mocked(publishingApi.deleteConnection).mockRejectedValue(new Error("Nope."));
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    fireEvent.click(
      screen.getByRole("dialog").querySelector("button[aria-label='Disconnect WordPress']")!,
    );
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — accessibility", () => {
  it("all inputs have visible labels after selecting self-hosted", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    expect(screen.getByLabelText("WordPress site URL")).toBeInTheDocument();
    expect(screen.getByLabelText("WordPress Username")).toBeInTheDocument();
    expect(screen.getByLabelText("Application Password")).toBeInTheDocument();
  });

  it("disconnect dialog has role=dialog", () => {
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — OAuth platforms", () => {
  it("X platform renders Connect X as anchor link with correct href", () => {
    renderCard({ platform: "x", connected: false });
    const link = screen.getByRole("link", { name: "Connect X" });
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute("href", "/api/auth/x?client_id=client-123");
  });

  it("LinkedIn platform renders Connect LinkedIn as anchor link with correct href", () => {
    renderCard({ platform: "linkedin", connected: false });
    const link = screen.getByRole("link", { name: "Connect LinkedIn" });
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute("href", "/api/auth/linkedin?client_id=client-123");
  });

  it("carries the Post my media return on the sign-in link (batch 10)", () => {
    render(
      <PlatformConnectionCard clientId="client-123" connection={{ platform: "x", connected: false }} oauthReturnTo="media" />,
      { wrapper }
    );
    expect(screen.getByRole("link", { name: "Connect X" })).toHaveAttribute(
      "href",
      "/api/auth/x?client_id=client-123&return_to=media"
    );
  });
});

describe("PlatformConnectionCard — Meta platforms connected state", () => {
  it("instagram connected shows Connected status and Disconnect button", () => {
    renderCard({
      platform: "instagram",
      connected: true,
      account_identifier: "@mybrand",
    });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("@mybrand")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Disconnect Instagram" })
    ).toBeInTheDocument();
  });

  it("facebook_page connected shows Connected status and Disconnect button", () => {
    renderCard({
      platform: "facebook_page",
      connected: true,
      account_identifier: "My Brand Page",
    });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("My Brand Page")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Disconnect Facebook" })
    ).toBeInTheDocument();
  });

  it("threads connected shows Connected status and Disconnect button", () => {
    renderCard({
      platform: "threads",
      connected: true,
      account_identifier: "@mybrand",
    });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect Threads" })).toBeInTheDocument();
  });

  it("instagram not connected renders no connect button (handled by MetaPlatformsSection)", () => {
    renderCard({ platform: "instagram", connected: false });
    // Meta platforms in disconnected state render no button (MetaPlatformsSection handles it)
    expect(screen.queryByRole("link", { name: /Connect Instagram/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Connect/ })).not.toBeInTheDocument();
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("clicking Disconnect on instagram opens confirmation dialog", () => {
    renderCard({
      platform: "instagram",
      connected: true,
      account_identifier: "@mybrand",
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Disconnect Instagram" })
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("confirming Disconnect on facebook_page calls deleteConnection with facebook_page", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);

    renderCard({
      platform: "facebook_page",
      connected: true,
      account_identifier: "My Brand Page",
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Disconnect Facebook" })
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      dialog.querySelector("button[aria-label='Disconnect Facebook']")!
    );

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith(
        "client-123",
        "facebook_page"
      );
    });
  });

  it("confirming Disconnect on threads calls deleteConnection with threads", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);

    renderCard({
      platform: "threads",
      connected: true,
      account_identifier: "@mybrand",
    });
    fireEvent.click(screen.getByRole("button", { name: "Disconnect Threads" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      dialog.querySelector("button[aria-label='Disconnect Threads']")!
    );

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith(
        "client-123",
        "threads"
      );
    });
  });
});

describe("PlatformConnectionCard — LinkedIn org-capable reconnect hint (Story 5.8)", () => {
  afterEach(() => {
    delete process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED;
  });

  it("shows reconnect hint when linkedin_org_capable is false", () => {
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      linkedin_org_capable: false,
    });
    expect(screen.getByText(/New: publish to a Company Page you manage/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Reconnect to enable/ });
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute("href", "/api/auth/linkedin?client_id=client-123");
  });

  it("does NOT show reconnect hint when linkedin_org_capable is true", () => {
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      linkedin_org_capable: true,
    });
    expect(screen.queryByText(/New: publish to a Company Page you manage/)).not.toBeInTheDocument();
  });

  it("ignores the build-time org posting flag", () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "false";
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      linkedin_org_capable: false,
    });
    expect(screen.getByText(/New: publish to a Company Page you manage/)).toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — LinkedIn posting destination", () => {
  afterEach(() => {
    delete process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED;
  });

  const orgTarget: PlatformConnectionStatus = {
    platform: "linkedin",
    connected: true,
    account_identifier: "Alice",
    linkedin_target: "organization",
    linkedin_org_name: "Acme",
    linkedin_org_capable: true,
  };

  it("saves Personal Account when switching from a Company Page, with the flag off", async () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "false";
    vi.mocked(publishingApi.updateLinkedInTarget).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof publishingApi.updateLinkedInTarget>>,
    );
    renderCard(orgTarget);
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByRole("radio", { name: "Personal Account" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(publishingApi.updateLinkedInTarget).toHaveBeenCalledWith("client-123", {
        target: "personal",
      });
    });
    await waitFor(() => {
      expect(screen.queryByText("Posting destination")).not.toBeInTheDocument();
    });
  });

  it("Company Page is always selectable", () => {
    vi.mocked(publishingApi.getLinkedInOrganizations).mockResolvedValue({ organizations: [] } as unknown as Awaited<ReturnType<typeof publishingApi.getLinkedInOrganizations>>);
    renderCard({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const company = screen.getByRole("radio", { name: "Company Page" });
    expect(company).toBeEnabled();
    expect(company).not.toHaveAttribute("aria-disabled");
    fireEvent.click(company);
    expect(publishingApi.getLinkedInOrganizations).toHaveBeenCalledWith("client-123");
  });

  it("moves between targets with the arrow keys without loading Pages until Enter", async () => {
    vi.mocked(publishingApi.getLinkedInOrganizations).mockClear();
    vi.mocked(publishingApi.getLinkedInOrganizations).mockResolvedValue({ organizations: [] } as unknown as Awaited<ReturnType<typeof publishingApi.getLinkedInOrganizations>>);
    renderCard({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("radiogroup", { name: "Posting destination" })).toBeInTheDocument();
    const personal = screen.getByRole("radio", { name: "Personal Account" });
    const company = screen.getByRole("radio", { name: "Company Page" });
    personal.focus();
    fireEvent.keyDown(personal, { key: "ArrowDown" });
    expect(company).toHaveFocus();
    expect(company).toHaveAttribute("aria-checked", "false");
    expect(publishingApi.getLinkedInOrganizations).not.toHaveBeenCalled();
    fireEvent.keyDown(company, { key: "Enter" });
    expect(company).toHaveAttribute("aria-checked", "true");
    expect(publishingApi.getLinkedInOrganizations).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/No pages found/)).toBeInTheDocument();
  });

  it("lists Pages as a radio group and saves the chosen Page", async () => {
    vi.mocked(publishingApi.getLinkedInOrganizations).mockResolvedValue({
      organizations: [
        { id: "o1", name: "Acme", follower_count: 1200 },
        { id: "o2", name: "Beta Co", follower_count: 30 },
      ],
    } as unknown as Awaited<ReturnType<typeof publishingApi.getLinkedInOrganizations>>);
    vi.mocked(publishingApi.updateLinkedInTarget).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof publishingApi.updateLinkedInTarget>>,
    );
    renderCard({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByRole("radio", { name: "Company Page" }));
    const beta = await screen.findByRole("radio", { name: "Beta Co" });
    expect(screen.getByRole("radio", { name: "Acme" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(beta);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(publishingApi.updateLinkedInTarget).toHaveBeenCalledWith("client-123", {
        target: "organization",
        org_id: "o2",
        org_name: "Beta Co",
      });
    });
  });

  it("shows the save error when saving Personal Account fails", async () => {
    vi.mocked(publishingApi.updateLinkedInTarget).mockRejectedValue(new Error("Could not save."));
    renderCard(orgTarget);
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByRole("radio", { name: "Personal Account" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not save.");
  });
});

describe("PlatformConnectionCard — WordPress.com sub-choice", () => {
  it("test_wordpress_connect_shows_type_picker — clicking Connect shows type picker, not form", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    expect(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "WordPress.com: free or paid site hosted by Automattic" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Application Password")).not.toBeInTheDocument();
  });

  it("test_wordpress_selfhosted_selection_reveals_form — Self-hosted click shows 3-field form", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    expect(screen.getByLabelText("WordPress site URL")).toBeInTheDocument();
    expect(screen.getByLabelText("WordPress Username")).toBeInTheDocument();
    expect(screen.getByLabelText("Application Password")).toBeInTheDocument();
  });

  it("test_wordpress_com_selection_reveals_oauth_button — WordPress.com click shows OAuth link", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "WordPress.com: free or paid site hosted by Automattic" }));
    const link = screen.getByRole("link", { name: "Connect with WordPress.com via OAuth" });
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute("href", "/api/auth/wordpress-com?client_id=client-123");
    expect(screen.getByText("You will be redirected to WordPress.com to authorize access.")).toBeInTheDocument();
  });

  it("test_wordpress_back_navigation — Back button from self-hosted returns to type picker", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    fireEvent.click(screen.getByRole("button", { name: "Back to WordPress hosting type selection" }));
    expect(screen.getByText("Where is your WordPress site hosted?")).toBeInTheDocument();
    expect(screen.queryByLabelText("WordPress site URL")).not.toBeInTheDocument();
  });

  it("test_wordpress_com_disconnect_uses_correct_platform — connected_via=wordpress-com calls deleteConnection with wordpress-com", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);

    const wpcomConnected: PlatformConnectionStatus = {
      platform: "wordpress",
      connected: true,
      account_identifier: "https://mysite.wordpress.com",
      connected_via: "wordpress-com",
    };
    renderCard(wpcomConnected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(dialog.querySelector("button[aria-label='Disconnect WordPress']")!);

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith("client-123", "wordpress-com");
    });
  });
});

describe("PlatformConnectionCard mobile layout (Story 22.4)", () => {
  it("stacks the header below md and keeps the desktop row classes", () => {
    renderCard(notConnected);
    const action = screen.getByRole("button", { name: "Connect WordPress" });
    const actionWrapper = action.parentElement as HTMLElement;
    const header = actionWrapper.parentElement as HTMLElement;
    expect(header).toHaveClass("flex", "items-start", "justify-between", "gap-4");
    expect(header).toHaveClass("max-md:flex-col", "max-md:items-stretch");
    expect(actionWrapper).toHaveClass("shrink-0", "max-md:w-full");
    expect(action).toHaveClass("max-md:w-full", "max-md:justify-center", "max-md:min-h-[44px]");
  });

  it("makes OAuth connect anchors full width with a 44px floor on mobile", () => {
    renderCard({ platform: "linkedin", connected: false });
    const anchor = screen.getByRole("link", { name: "Connect LinkedIn" });
    expect(anchor).toHaveClass("inline-block", "max-md:w-full", "max-md:justify-center", "max-md:min-h-[44px]");
  });

  it("gives Disconnect a 44px mobile target", () => {
    renderCard(connected);
    expect(screen.getByRole("button", { name: "Disconnect WordPress" })).toHaveClass("max-md:min-h-[44px]");
  });

  it("marks the disconnect confirm buttons as the modal action bar", () => {
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    const confirm = Array.from(dialog.querySelectorAll("button")).find(
      (b) => b.textContent === "Disconnect"
    ) as HTMLElement;
    expect(confirm.parentElement).toHaveAttribute("data-modal-actions");
  });

  it("uses 16px label-above-input credential fields on mobile", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    const input = screen.getByLabelText("WordPress site URL");
    expect(input).toHaveClass("text-sm", "max-md:text-base", "w-full");
    const label = document.querySelector(`label[for="${input.id}"]`) as HTMLElement;
    expect(label).toHaveClass("block");
    expect(label.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
