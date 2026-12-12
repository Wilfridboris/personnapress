import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const changePassword = vi.hoisted(() => vi.fn());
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
  return { APIError, accountApi: { changePassword } };
});

import { ChangePasswordForm, passwordBytes } from "@/app/(app)/account/ChangePasswordForm";
import { APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";

function submit(current: string, next: string, confirm = next) {
  fireEvent.change(screen.getByLabelText("Current password"), { target: { value: current } });
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: next } });
  fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
  fireEvent.click(screen.getByRole("button", { name: "Change password" }));
}

beforeEach(() => {
  changePassword.mockReset();
  useUIStore.setState({ toasts: [] });
});

describe("ChangePasswordForm", () => {
  it("counts UTF-8 bytes, not characters", () => {
    expect(passwordBytes("abc")).toBe(3);
    expect(passwordBytes("é".repeat(36))).toBe(72);
    expect(passwordBytes("密")).toBe(3);
  });

  it.each([
    ["b".repeat(73), "73 ASCII bytes"],
    ["é".repeat(37), "37 two-byte characters (74 bytes)"],
  ])("refuses %s (%s) on the new password field without sending", (next) => {
    render(<ChangePasswordForm />);
    submit("old-password", next);
    const field = screen.getByLabelText("New password");
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription(expect.stringContaining("Use at most 72 bytes."));
    expect(changePassword).not.toHaveBeenCalled();
  });

  it("sends a 72-byte multibyte password", async () => {
    changePassword.mockResolvedValue({ message: "Password changed." });
    render(<ChangePasswordForm />);
    submit("old-password", "é".repeat(36));
    await waitFor(() => expect(changePassword).toHaveBeenCalledWith("old-password", "é".repeat(36)));
  });

  it("shows a 422 on the new password field, never the raw message", async () => {
    changePassword.mockRejectedValue(new APIError("value_error: password_too_long", "VALIDATION_ERROR", 422));
    render(<ChangePasswordForm />);
    submit("old-password", "new-password");
    const field = screen.getByLabelText("New password");
    await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"));
    expect(field).toHaveAccessibleDescription(expect.stringContaining("Use at most 72 bytes."));
    expect(screen.queryByText(/password_too_long/)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([[500], [502], [0]])("shows the plain failure message on a %s", async (status) => {
    changePassword.mockRejectedValue(new APIError("Internal Server Error", "UNKNOWN_ERROR", status));
    render(<ChangePasswordForm />);
    submit("old-password", "new-password");
    expect(await screen.findByRole("alert")).toHaveTextContent("The password was not changed. Try again.");
    expect(screen.queryByText("Internal Server Error")).not.toBeInTheDocument();
  });

  it("shows the toast after a change", async () => {
    changePassword.mockResolvedValue({ message: "Password changed." });
    render(<ChangePasswordForm />);
    submit("old-password", "new-password");
    await waitFor(() => expect(useUIStore.getState().toasts.map((t) => t.message)).toEqual(["Password changed."]));
  });
});
