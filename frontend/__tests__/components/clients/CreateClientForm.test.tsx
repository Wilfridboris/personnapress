import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within, waitFor } from "@testing-library/react";

const mockFetchAPI = vi.fn();
const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: vi.fn(), refresh: vi.fn() }),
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
    fetchAPI: (...args: unknown[]) => mockFetchAPI(...args),
    APIError,
  };
});

import { CreateClientForm } from "@/components/clients/CreateClientForm";
import { useClientStore } from "@/lib/stores/useClientStore";

describe("CreateClientForm submit button", () => {
  beforeEach(() => {
    mockFetchAPI.mockReset();
    mockPush.mockReset();
  });

  it("is named Create client when idle", () => {
    render(<CreateClientForm />);
    const submit = screen.getByRole("button", { name: "Create client" });
    expect(submit).toHaveAttribute("type", "submit");
    expect(submit).not.toHaveAttribute("aria-busy");
  });

  it("shows Creating and ignores a second click while the request is pending", async () => {
    mockFetchAPI.mockReturnValue(new Promise(() => {}));
    render(<CreateClientForm />);
    fireEvent.change(screen.getByLabelText("Client name"), { target: { value: "Acme" } });
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));

    const submit = await screen.findByRole("button", { name: "Creating" });
    expect(submit).toHaveAttribute("aria-busy", "true");
    expect(submit).toHaveAttribute("aria-disabled", "true");
    expect(within(submit).getByText("Creating")).not.toHaveAttribute("aria-hidden");
    expect(within(submit).getByText("Create client")).toHaveAttribute("aria-hidden", "true");
    await waitFor(() => expect(mockFetchAPI).toHaveBeenCalledTimes(1));

    fireEvent.click(submit);
    expect(mockFetchAPI).toHaveBeenCalledTimes(1);
  });
});

describe("CreateClientForm Skip for now", () => {
  it("goes back to All clients and says so when the user has a Client", () => {
    useClientStore.setState({
      clients: [{ id: "c1", name: "Acme", website_url: null, brand_voice_profile_status: "ready", campaign_count: 0 }],
      isInitialized: true,
    });
    render(<CreateClientForm />);
    expect(screen.getByRole("link", { name: "Back to All clients" })).toHaveAttribute("href", "/clients");
    expect(screen.queryByText("Skip for now")).not.toBeInTheDocument();
  });

  it("goes back to the Dashboard and says so when the user has no Client", () => {
    useClientStore.setState({ clients: [], isInitialized: true, activeClientId: null });
    render(<CreateClientForm />);
    expect(screen.getByRole("link", { name: "Back to Dashboard" })).toHaveAttribute("href", "/dashboard");
  });

  it("waits for the Client list: a remembered active Client means All clients", () => {
    useClientStore.setState({ clients: [], isInitialized: false, activeClientId: "c1" });
    render(<CreateClientForm />);
    expect(screen.getByRole("link", { name: "Back to All clients" })).toHaveAttribute("href", "/clients");
  });

  it("waits for the Client list: without a remembered Client the link is a neutral Back", () => {
    useClientStore.setState({ clients: [], isInitialized: false, activeClientId: null });
    render(<CreateClientForm />);
    expect(screen.getByRole("link", { name: "Back" })).toHaveAttribute("href", "/dashboard");
    expect(screen.queryByRole("link", { name: "Back to Dashboard" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Back to All clients" })).not.toBeInTheDocument();
  });

  it("uses sentence-case labels", () => {
    render(<CreateClientForm />);
    expect(screen.getByText("Client name").className).not.toContain("uppercase");
  });
});
