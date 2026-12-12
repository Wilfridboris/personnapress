import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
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
    listGitHubRepos: vi.fn(async () => ({ repos: [] })),
    detectFramework: vi.fn(),
    setFramework: vi.fn(),
    updateGitHubSettings: vi.fn(),
    selectGitHubRepo: vi.fn(),
    getExistingGithubInstallationId: vi.fn(),
    connectGithubDirect: vi.fn(),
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
    fireEvent.change(screen.getByLabelText("WordPress username"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Application password"), {
      target: { value: "pass pass pass" },
    });

    fireEvent.click(within(screen.getByRole("article")).getByRole("button", { name: "Connect" }));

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
    fireEvent.change(screen.getByLabelText("WordPress username"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Application password"), {
      target: { value: "wrongpass" },
    });
    fireEvent.click(within(screen.getByRole("article")).getByRole("button", { name: "Connect" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("WordPress site URL")).toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — connected", () => {
  it("shows the Connected badge and where it posts", () => {
    renderCard(connected);
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "WordPress, mysite.com" })).toBeInTheDocument();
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
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    // Confirm inside dialog
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith("client-123", "wordpress");
    });
  });

  it("a successful disconnect closes the dialog", async () => {
    vi.mocked(publishingApi.deleteConnection).mockResolvedValue(undefined);
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));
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
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));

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
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));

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
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));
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
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));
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
    expect(screen.getByLabelText("WordPress username")).toBeInTheDocument();
    expect(screen.getByLabelText("Application password")).toBeInTheDocument();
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
    expect(screen.getByRole("heading", { name: "Instagram, @mybrand" })).toBeInTheDocument();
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
    expect(screen.getByRole("heading", { name: "Facebook, My Brand Page" })).toBeInTheDocument();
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

  it("instagram not connected offers the shared Facebook and Instagram sign-in and says so", () => {
    renderCard({ platform: "instagram", connected: false });
    expect(screen.getByRole("link", { name: "Connect Facebook and Instagram" })).toHaveAttribute(
      "href",
      "/api/auth/meta?client_id=client-123",
    );
    expect(screen.getByText(/Instagram and Facebook share one sign-in/)).toBeInTheDocument();
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("a locked Meta card has no sign-in and names the beta", () => {
    render(
      <PlatformConnectionCard clientId="client-123" connection={{ platform: "threads", connected: false }} metaLocked />,
      { wrapper },
    );
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("Available to invited beta testers.")).toBeInTheDocument();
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
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect Facebook" }));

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
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect Threads" }));

    await waitFor(() => {
      expect(publishingApi.deleteConnection).toHaveBeenCalledWith(
        "client-123",
        "threads"
      );
    });
  });
});

function renderLinkedIn(connection: PlatformConnectionStatus, linkedinOrgPostingEnabled = true) {
  return render(
    <PlatformConnectionCard
      clientId="client-123"
      connection={connection}
      linkedinOrgPostingEnabled={linkedinOrgPostingEnabled}
    />,
    { wrapper },
  );
}

describe("PlatformConnectionCard — LinkedIn Company Page gate (s32)", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
  });
  afterEach(() => {
    delete process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED;
  });

  const alice: PlatformConnectionStatus = {
    platform: "linkedin",
    connected: true,
    account_identifier: "Alice",
    linkedin_org_capable: false,
  };

  it("offers the reconnect hint when both flags are on and the sign-in lacks the org scopes", () => {
    renderLinkedIn(alice);
    expect(screen.getByText(/New: publish to a Company Page you manage/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Reconnect to enable/ })).toHaveAttribute(
      "href",
      "/api/auth/linkedin?client_id=client-123",
    );
    expect(screen.queryByText("Posting to a Company Page is not available yet.")).toBeNull();
  });

  it("does not show the hint once the sign-in has the org scopes", () => {
    renderLinkedIn({ ...alice, linkedin_org_capable: true });
    expect(screen.queryByText(/New: publish to a Company Page you manage/)).toBeNull();
  });

  it.each([
    ["the build flag is off", "false", true],
    ["the backend flag is off", "true", false],
  ])("says inline that Company Pages are not available when %s", (_name, buildFlag, backendFlag) => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = buildFlag;
    renderLinkedIn(alice, backendFlag);
    expect(screen.getByText("Posting to a Company Page is not available yet.")).toBeInTheDocument();
    expect(screen.queryByText(/New: publish to a Company Page/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Change where it posts" })).toBeNull();
  });

  it("says it on a LinkedIn card that is not connected too", () => {
    renderLinkedIn({ platform: "linkedin", connected: false }, false);
    expect(screen.getByText("Posting to a Company Page is not available yet.")).toBeInTheDocument();
  });
});

describe("PlatformConnectionCard — LinkedIn posting destination", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
  });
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

  it("names the Company Page it posts to", () => {
    renderLinkedIn(orgTarget);
    expect(screen.getByRole("heading", { name: "LinkedIn, Acme page" })).toBeInTheDocument();
  });

  it("lets a Company Page target switch back to Personal Account when Company Pages are off", async () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "false";
    vi.mocked(publishingApi.updateLinkedInTarget).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof publishingApi.updateLinkedInTarget>>,
    );
    renderLinkedIn(orgTarget);
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
    expect(screen.queryByRole("radio", { name: "Company Page" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Personal Account" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(publishingApi.updateLinkedInTarget).toHaveBeenCalledWith("client-123", {
        target: "personal",
      });
    });
    await waitFor(() => {
      expect(screen.queryByText("Where LinkedIn posts go")).not.toBeInTheDocument();
    });
  });

  it("offers Company Page when both flags are on", () => {
    vi.mocked(publishingApi.getLinkedInOrganizations).mockResolvedValue({ organizations: [] } as unknown as Awaited<ReturnType<typeof publishingApi.getLinkedInOrganizations>>);
    renderLinkedIn({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
    const company = screen.getByRole("radio", { name: "Company Page" });
    expect(company).toBeEnabled();
    fireEvent.click(company);
    expect(publishingApi.getLinkedInOrganizations).toHaveBeenCalledWith("client-123");
  });

  it("moves between targets with the arrow keys without loading Pages until Enter", async () => {
    vi.mocked(publishingApi.getLinkedInOrganizations).mockClear();
    vi.mocked(publishingApi.getLinkedInOrganizations).mockResolvedValue({ organizations: [] } as unknown as Awaited<ReturnType<typeof publishingApi.getLinkedInOrganizations>>);
    renderLinkedIn({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
    expect(screen.getByRole("radiogroup", { name: "Where LinkedIn posts go" })).toBeInTheDocument();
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
    renderLinkedIn({ ...orgTarget, linkedin_target: "personal", linkedin_org_name: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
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
    renderLinkedIn(orgTarget);
    fireEvent.click(screen.getByRole("button", { name: "Change where it posts" }));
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
    expect(screen.queryByLabelText("Application password")).not.toBeInTheDocument();
  });

  it("test_wordpress_selfhosted_selection_reveals_form — Self-hosted click shows 3-field form", () => {
    renderCard(notConnected);
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "Self-hosted WordPress: your own server or managed host" }));
    expect(screen.getByLabelText("WordPress site URL")).toBeInTheDocument();
    expect(screen.getByLabelText("WordPress username")).toBeInTheDocument();
    expect(screen.getByLabelText("Application password")).toBeInTheDocument();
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
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect WordPress" }));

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
    expect(anchor).toHaveClass("inline-flex", "max-md:w-full", "justify-center", "max-md:min-h-[44px]");
  });

  it("gives Disconnect a 44px mobile target", () => {
    renderCard(connected);
    expect(screen.getByRole("button", { name: "Disconnect WordPress" })).toHaveClass("max-md:min-h-[44px]");
  });

  it("marks the disconnect confirm buttons as the modal action bar", () => {
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    const dialog = screen.getByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Disconnect WordPress" });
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

describe("PlatformConnectionCard — health (s33)", () => {
  it("shows Reconnect needed for an expired LinkedIn sign-in, with Reconnect LinkedIn", () => {
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      health: "reconnect_needed",
      reconnect_reason: "expired",
      token_expires_at: "2026-12-01T00:00:00Z",
      missing_permissions: [],
    });
    const card = screen.getByRole("article");
    expect(within(card).getByText("Reconnect needed")).toBeInTheDocument();
    expect(within(card).queryByText("Connected")).toBeNull();
    expect(within(card).getByText("The sign-in expired.")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Reconnect LinkedIn" })).toHaveAttribute(
      "href",
      "/api/auth/linkedin?client_id=client-123",
    );
    // Disconnect stays as the quiet action.
    expect(within(card).getByRole("button", { name: "Disconnect LinkedIn" })).toBeInTheDocument();
  });

  it.each([
    ["refresh_failed", "PersonnaPress could not renew the sign-in."],
    ["signed_out", "X signed PersonnaPress out."],
    [null, "Sign in to X again to keep posting."],
  ] as const)("explains the reason %s in plain words", (reason, line) => {
    renderCard({
      platform: "x",
      connected: true,
      account_identifier: "fastiads",
      health: "reconnect_needed",
      reconnect_reason: reason,
    });
    expect(screen.getByText("Reconnect needed")).toBeInTheDocument();
    expect(screen.getByText(line)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "X, @fastiads" })).toBeInTheDocument();
  });

  it("shows Missing permission naming what is missing, with Reconnect X to grant it", () => {
    renderCard({
      platform: "x",
      connected: true,
      account_identifier: "@fastiads",
      health: "missing_permission",
      reconnect_reason: null,
      missing_permissions: ["Upload media to X"],
    });
    expect(screen.getByText("Missing permission")).toBeInTheDocument();
    expect(screen.getByText(/Not allowed yet: Upload media to X\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reconnect X" })).toHaveAttribute("href", "/api/auth/x?client_id=client-123");
  });

  it("reconnects Instagram through the shared Meta sign-in", () => {
    renderCard({ platform: "instagram", connected: true, account_identifier: "acme", health: "reconnect_needed", reconnect_reason: "signed_out" });
    expect(screen.getByRole("link", { name: "Reconnect Instagram" })).toHaveAttribute(
      "href",
      "/api/auth/meta?client_id=client-123",
    );
    expect(screen.getByText("Instagram signed PersonnaPress out.")).toBeInTheDocument();
  });

  it("reconnects WordPress.com through its sign-in", () => {
    renderCard({
      platform: "wordpress",
      connected: true,
      connected_via: "wordpress-com",
      account_identifier: "https://acme.wordpress.com",
      health: "reconnect_needed",
      reconnect_reason: "signed_out",
    });
    expect(screen.getByRole("link", { name: "Reconnect WordPress" })).toHaveAttribute(
      "href",
      "/api/auth/wordpress-com?client_id=client-123",
    );
  });

  it("reconnects a self-hosted WordPress site by opening its fields in the card", () => {
    renderCard({ ...connected, health: "reconnect_needed", reconnect_reason: "signed_out" });
    fireEvent.click(screen.getByRole("button", { name: "Reconnect WordPress" }));
    expect(within(screen.getByRole("article")).getByLabelText("WordPress site URL")).toBeInTheDocument();
  });

  it("reads Connected when the backend sends no health", () => {
    renderCard({ platform: "x", connected: true, account_identifier: "@fastiads" });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Reconnect/ })).toBeNull();
  });
});

describe("PlatformConnectionCard — Disconnect dialog (s32)", () => {
  it("is a danger ConfirmDialog listing what goes, with Cancel focused first", () => {
    renderCard({ platform: "linkedin", connected: true, account_identifier: "Alice" });
    fireEvent.click(screen.getByRole("button", { name: "Disconnect LinkedIn" }));
    const dialog = screen.getByRole("dialog", { name: "Disconnect LinkedIn?" });
    expect(within(dialog).getByText("Scheduled posts to LinkedIn will not go out.")).toBeInTheDocument();
    expect(within(dialog).getByText("The access token is deleted from PersonnaPress.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
  });

  it("names the application password for a self-hosted WordPress site", () => {
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    expect(
      within(screen.getByRole("dialog")).getByText("The application password is deleted from PersonnaPress."),
    ).toBeInTheDocument();
  });

  it("says the GitHub app installation stays", () => {
    renderCard({ platform: "github_pages", connected: true, account_identifier: "acme/blog" });
    expect(screen.getByRole("heading", { name: "GitHub Pages, acme/blog" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect GitHub Pages" }));
    const dialog = screen.getByRole("dialog", { name: "Disconnect GitHub Pages?" });
    expect(within(dialog).getByText(/stays installed on GitHub/)).toBeInTheDocument();
    expect(within(dialog).getByText("Scheduled posts to GitHub Pages will not go out.")).toBeInTheDocument();
  });

  it("never uses window.confirm", () => {
    const confirmSpy = vi.spyOn(window, "confirm");
    renderCard(connected);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect WordPress" }));
    expect(confirmSpy).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });
});

describe("PlatformConnectionCard — sign-in returns (s32)", () => {
  const CAMPAIGN = "22222222-3333-4444-8555-666666666666";

  it("carries the Connections tab return on sign-in links, including WordPress.com", () => {
    render(
      <PlatformConnectionCard clientId="client-123" connection={notConnected} oauthReturnTo="connections" />,
      { wrapper },
    );
    fireEvent.click(screen.getByRole("button", { name: "Connect WordPress" }));
    fireEvent.click(screen.getByRole("button", { name: "WordPress.com: free or paid site hosted by Automattic" }));
    expect(screen.getByRole("link", { name: "Connect with WordPress.com via OAuth" })).toHaveAttribute(
      "href",
      "/api/auth/wordpress-com?client_id=client-123&return_to=connections",
    );
  });

  it("carries the Campaign return with its id on a reconnect link", () => {
    render(
      <PlatformConnectionCard
        clientId="client-123"
        connection={{ platform: "threads", connected: true, health: "reconnect_needed", reconnect_reason: "expired" }}
        oauthReturnTo="campaign"
        campaignId={CAMPAIGN}
      />,
      { wrapper },
    );
    expect(screen.getByRole("link", { name: "Reconnect Threads" })).toHaveAttribute(
      "href",
      `/api/auth/threads?client_id=client-123&return_to=campaign&campaign_id=${CAMPAIGN}`,
    );
  });
});

describe("PlatformConnectionCard — review round (s32, s33)", () => {
  afterEach(() => {
    delete process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED;
    vi.useRealTimers();
  });

  it("adds 'page' to a Facebook name that does not end with it", () => {
    renderCard({ platform: "facebook_page", connected: true, account_identifier: "Acme Bakery" });
    expect(screen.getByRole("heading", { name: "Facebook, Acme Bakery page" })).toBeInTheDocument();
  });

  it("treats a missing backend flag as off, even with the build flag on", () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
    renderCard({ platform: "linkedin", connected: true, account_identifier: "Alice", linkedin_org_capable: false });
    expect(screen.getByText("Posting to a Company Page is not available yet.")).toBeInTheDocument();
    expect(screen.queryByText(/New: publish to a Company Page/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Change where it posts" })).toBeNull();
  });

  it("build flag on, backend flag off: no Company Page offer", () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
    render(
      <PlatformConnectionCard
        clientId="client-123"
        connection={{ platform: "linkedin", connected: true, account_identifier: "Alice", linkedin_org_capable: false }}
        linkedinOrgPostingEnabled={false}
      />,
      { wrapper },
    );
    expect(screen.getByText("Posting to a Company Page is not available yet.")).toBeInTheDocument();
    expect(screen.queryByText(/New: publish to a Company Page/)).toBeNull();
  });

  it("a Company Page target while Company Pages are off gets one message and the way back to the profile", () => {
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      linkedin_target: "organization",
      linkedin_org_name: "Acme",
      linkedin_org_capable: true,
    });
    const card = screen.getByRole("article");
    expect(
      within(card).getByText(/Posting to a Company Page is not available yet\. Posts go nowhere until you switch to your profile\./),
    ).toBeInTheDocument();
    expect(within(card).getAllByText(/Company Page is not available yet/)).toHaveLength(1);
    expect(within(card).queryByText(/Posts to the Company Page/)).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Change where it posts" }));
    expect(screen.getByRole("radio", { name: "Personal Account" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Company Page" })).toBeNull();
  });

  it("says 'Posts to the Company Page.' when the Page has no stored name", () => {
    process.env.NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED = "true";
    render(
      <PlatformConnectionCard
        clientId="client-123"
        connection={{ platform: "linkedin", connected: true, account_identifier: "Alice", linkedin_target: "organization", linkedin_org_capable: true }}
        linkedinOrgPostingEnabled
      />,
      { wrapper },
    );
    expect(screen.getByText(/Posts to the Company Page\./)).toBeInTheDocument();
  });

  it("names GitHub Pages in its reconnect reason", () => {
    renderCard({ platform: "github_pages", connected: true, account_identifier: "acme/blog", health: "reconnect_needed", reconnect_reason: "signed_out" });
    expect(screen.getByText("GitHub Pages signed PersonnaPress out.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reconnect GitHub Pages" })).toBeInTheDocument();
  });

  it("warns two weeks before a sign-in expires, with Reconnect as the secondary action", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2027-01-25T12:00:00Z"));
    renderCard({
      platform: "linkedin",
      connected: true,
      account_identifier: "Alice",
      health: "connected",
      token_expires_at: "2027-02-03T12:00:00Z",
    });
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("The sign-in expires on 3 Feb. Reconnect LinkedIn before then.")).toBeInTheDocument();
    const reconnect = screen.getByRole("link", { name: "Reconnect LinkedIn" });
    expect(reconnect).toHaveClass("bg-transparent");
    expect(reconnect).not.toHaveClass("bg-ink");
  });

  it("does not warn when the expiry is further off", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2027-01-01T12:00:00Z"));
    renderCard({ platform: "linkedin", connected: true, account_identifier: "Alice", token_expires_at: "2027-03-01T12:00:00Z" });
    expect(screen.queryByText(/The sign-in expires on/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Reconnect LinkedIn" })).toBeNull();
  });

  it("gives sign-in links the kit focus outline and a 44px target", () => {
    renderCard({ platform: "x", connected: false });
    const link = screen.getByRole("link", { name: "Connect X" });
    expect(link).toHaveClass("min-h-11", "focus-visible:outline-2", "focus-visible:outline-offset-2", "focus-visible:outline-ink");
    expect(link.className).not.toMatch(/md:min-h-8/);
  });
});
