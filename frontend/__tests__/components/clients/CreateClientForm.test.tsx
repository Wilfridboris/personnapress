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
