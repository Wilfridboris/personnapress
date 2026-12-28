import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

// As the patched replaceState of Next: a state of its own leaves its router, so useSearchParams, as it was.
const nav = vi.hoisted(() => ({ replace: vi.fn(), search: "", cookies: {} as Record<string, string> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name in nav.cookies ? { value: nav.cookies[name] } : undefined) }),
}));

import VerifyEmailConfirmPage from "@/app/(auth)/verify-email/confirm/page";
import { GET as oldRoute } from "@/app/api/auth/verify-email/route";
import { SIGNUP_EMAIL_KEY } from "@/lib/signupEmail";

const ADDRESS = "/verify-email/confirm";
const fetchMock = vi.fn();
const base64 = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
const tokenFor = (sub: string) => `${base64({ alg: "HS256" })}.${base64({ sub })}.sig`;
const LINK = tokenFor("new@example.com");

const response = (status: number, body: unknown) => Response.json(body as object, { status });
const refusal = (status: number, code: string, detail = {}) =>
  response(status, { detail: { error: { code, message: "From the server.", detail } } });
const needsPassword = () => refusal(403, "PASSWORD_REQUIRED", { email: "new@example.com" });

const heading = (name: string) => screen.getByRole("heading", { level: 1, name });
const button = (name: string) => screen.getByRole("button", { name });
const sent = (call = 0) => JSON.parse(fetchMock.mock.calls[call][1].body);
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
async function click(name: string) {
  await act(async () => {
    fireEvent.click(button(name));
  });
}

async function open(search = `token=${LINK}`) {
  nav.search = search;
  window.history.replaceState({ __NA: true }, "", `${ADDRESS}?${search}`);
  const real = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, "replaceState").mockImplementation((state, unused, url) => {
    if (!state?.__NA) nav.search = new URL(String(url), window.location.href).search;
    real(state, unused, url);
  });
  const { rerender } = render(await VerifyEmailConfirmPage());
  rerender(await VerifyEmailConfirmPage()); // the router tells the page about its new address
}

async function openPasswordForm() {
  fetchMock.mockResolvedValueOnce(needsPassword());
  await open();
  await click("Confirm your email");
}

async function openNewPasswordForm() {
  await openPasswordForm();
  await click("Set a new password instead");
}

beforeEach(() => {
  nav.replace.mockReset();
  nav.cookies = {};
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "new@example.com");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  window.sessionStorage.clear();
});

describe("opening the link", () => {
  it("sends nothing until the button is clicked, and takes the token out of the address", async () => {
    await open();
    await act(async () => {});
    expect(heading("Finish signing up")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(window.location.pathname + window.location.search).toBe(ADDRESS);
    expect(nav.search).toBe("");
  });

  it("still sends the token once it has left the address and the router", async () => {
    fetchMock.mockResolvedValue(response(200, { redirect_url: "/onboarding" }));
    await open();
    expect(nav.search).toBe("");
    await click("Confirm your email");
    expect(sent()).toEqual({ token: LINK });
  });

  it("names the address, and says what to do for someone who did not sign up", async () => {
    await open();
    expect(screen.getByText(/^Confirm that/)).toHaveTextContent("Confirm that new@example.com is yours.");
    expect(screen.getByText(/If you did not sign up for PersonPress, close this page\./)).toBeInTheDocument();
  });

  it.each([["token=abc"], [`token=${tokenFor("Pay now at evil.example")}`], [`token=${tokenFor("a".repeat(300) + "@b.co")}`]])(
    "names no address when the link holds none (%#)",
    async (search) => {
      await open(search);
      expect(screen.getByText("Confirm that this email address is yours.")).toBeInTheDocument();
    },
  );

  it("sets a new password at once, for a sign-up by somebody else in this browser", async () => {
    await open();
    await click("Set a new password instead");
    expect(heading("Set a new password")).toHaveFocus();
    expect(screen.getByText(/This replaces the password/)).toHaveTextContent(
      "This replaces the password chosen at sign-up for new@example.com.",
    );
    expect(fetchMock).not.toHaveBeenCalled();
    fetchMock.mockResolvedValueOnce(response(200, { redirect_url: "/onboarding" }));
    type("New password", "long-enough");
    type("Confirm new password", "long-enough");
    await click("Save and confirm your email");
    expect(sent()).toEqual({ token: LINK, new_password: "long-enough" });
  });

  it("goes back from there to the first screen", async () => {
    await open();
    await click("Set a new password instead");
    await click("Use your sign-up password");
    expect(heading("Finish signing up")).toHaveFocus();
  });

  it("without a token asks for the full link, as on a reload", async () => {
    await open("");
    expect(heading("Open the link in your email again")).toBeInTheDocument();
    expect(
      screen.getByText("This page needs the full link from the email. If you cannot find the email, request a new one."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/verify-email?new=1");
    expect(screen.getByRole("link", { name: "Log in." })).toHaveAttribute("href", "/login");
    expect(JSON.stringify(window.sessionStorage)).not.toContain(LINK);
  });
});

describe("one click in the browser that signed up", () => {
  it.each([
    ["/onboarding", "/onboarding"],
    ["/dashboard", "/dashboard"],
    ["https://evil.example", "/onboarding"],
  ])("with %s goes to %s and forgets the address", async (redirect_url, path) => {
    fetchMock.mockResolvedValue(response(200, { redirect_url }));
    await open();
    await click("Confirm your email");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/v1\/auth\/verify-email$/);
    expect(init).toMatchObject({ method: "POST", credentials: "include" });
    expect(sent()).toEqual({ token: LINK });
    expect(nav.replace).toHaveBeenCalledExactlyOnceWith(path);
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBeNull();
  });

  it("sends once for two quick clicks and shows that it works", async () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    await open();
    const confirm = button("Confirm your email");
    await act(async () => {
      fireEvent.click(confirm);
      fireEvent.click(confirm);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(button("Confirming")).toHaveAttribute("aria-busy", "true");
  });
});

describe("another browser", () => {
  it("asks for the password of the address, and moves the focus to the new title", async () => {
    await openPasswordForm();
    expect(heading("Enter the password you chose")).toHaveFocus();
    expect(screen.getByText(/We could not tell/)).toHaveTextContent(
      "We could not tell that you signed up in this browser. Enter the password for new@example.com to confirm your email.",
    );
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "current-password");
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBe("new@example.com");
  });

  it("confirms with the right password after a wrong one", async () => {
    await openPasswordForm();
    await click("Confirm your email");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Enter the password you chose.")).toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(refusal(401, "INVALID_CREDENTIALS"));
    type("Password", "wrong");
    await click("Confirm your email");
    const field = screen.getByLabelText("Password");
    expect(field).toHaveAccessibleDescription(/not the password chosen at sign-up/);
    expect(field).toHaveFocus();

    fetchMock.mockResolvedValueOnce(response(200, { redirect_url: "/onboarding" }));
    type("Password", "right");
    await click("Confirm your email");
    expect(sent(2)).toEqual({ token: LINK, password: "right" });
    expect(nav.replace).toHaveBeenCalledExactlyOnceWith("/onboarding");
  });

  it("calls a typed password that is too long the wrong one", async () => {
    await openPasswordForm();
    fetchMock.mockResolvedValueOnce(
      response(422, { detail: [{ loc: ["body", "password"], type: "string_too_long" }] }),
    );
    type("Password", "x".repeat(129));
    await click("Confirm your email");
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(/not the password chosen at sign-up/);
  });

  it("does nothing for the second click of a double click", async () => {
    await openPasswordForm();
    const twice = (name: string) => act(async () => void fireEvent.click(button(name), { detail: 2 }));
    await twice("Set a new password instead");
    expect(heading("Enter the password you chose")).toBeInTheDocument();
    await click("Set a new password instead");
    await twice("Use your sign-up password");
    expect(heading("Set a new password")).toBeInTheDocument();
  });

  it("clears the mismatch when the first password is corrected", async () => {
    await openNewPasswordForm();
    type("New password", "long-enouhg");
    type("Confirm new password", "long-enough");
    await click("Save and confirm your email");
    expect(screen.getByText("The passwords do not match.")).toBeInTheDocument();
    type("New password", "long-enough");
    expect(screen.queryByText("The passwords do not match.")).toBeNull();
  });

  it("sets a new password instead", async () => {
    await openNewPasswordForm();
    expect(heading("Set a new password")).toHaveFocus();
    const attempt = async (password: string, confirm: string) => {
      type("New password", password);
      type("Confirm new password", confirm);
      await click("Save and confirm your email");
    };
    for (const [password, confirm, message, label] of [
      ["short", "short", "Use at least 8 characters.", "New password"],
      ["é".repeat(37), "é".repeat(37), "Use a shorter password.", "New password"],
      ["long-enough", "long-enouhg", "The passwords do not match.", "Confirm new password"],
    ]) {
      await attempt(password, confirm);
      expect(screen.getByText(message)).toBeInTheDocument();
      expect(screen.getByLabelText(label)).toHaveFocus();
    }
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockResolvedValueOnce(
      response(422, { detail: [{ loc: ["body", "new_password"], type: "value_error" }] }),
    );
    await attempt("long-enough", "long-enough");
    expect(screen.getByText("Use a shorter password.")).toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(response(200, { redirect_url: "/onboarding" }));
    await attempt("long-enough", "long-enough");
    expect(sent(2)).toEqual({ token: LINK, new_password: "long-enough" });
    expect(nav.replace).toHaveBeenCalledExactlyOnceWith("/onboarding");
  });

  it("goes back to the password form with nothing typed left behind", async () => {
    await openNewPasswordForm();
    type("New password", "long-enough");
    await click("Use your sign-up password");
    expect(heading("Enter the password you chose")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });
});

describe("a link that does nothing any more", () => {
  it.each([
    [undefined, "/login"],
    ["ai-agents-cursor", "/login?next=ai-agents-cursor"],
    ["//evil.example", "/login"],
  ])("leads a confirmed account with the key %s to %s", async (key, href) => {
    if (key) nav.cookies.login_return = key;
    fetchMock.mockResolvedValue(response(200, { status: "already_verified" }));
    await open();
    await click("Confirm your email");
    expect(heading("Your email is already confirmed")).toHaveFocus();
    expect(screen.getByText("You can log in with your email and password.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute(
      "href",
      href.replace("/login", "/forgot-password"),
    );
    expect(screen.getByRole("link", { name: "Log in" })).toHaveAttribute("href", href);
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it.each([
    [() => Promise.reject(new TypeError("Failed to fetch"))],
    [() => Promise.resolve(new Response("gone", { status: 504 }))],
  ])("names the new password when its answer was lost and the retry finds a confirmed account (%#)", async (lost) => {
    await openNewPasswordForm();
    type("New password", "long-enough");
    type("Confirm new password", "long-enough");
    fetchMock.mockImplementationOnce(lost);
    await click("Save and confirm your email");
    fetchMock.mockResolvedValueOnce(response(200, { status: "already_verified" }));
    await click("Save and confirm your email");
    expect(heading("Your email is confirmed")).toHaveFocus();
    expect(screen.getByText("Log in with the new password you set, or reset it.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toBeInTheDocument();
  });

  it.each([
    [() => refusal(400, "TOKEN_EXPIRED"), /Links work for 24 hours/],
    [() => refusal(400, "TOKEN_INVALID"), /open the latest email/],
    [() => response(422, { detail: [{ loc: ["body", "token"], type: "string_too_long" }] }), /open the latest email/],
  ])("offers a new link (%#)", async (answer, message) => {
    fetchMock.mockResolvedValue(answer());
    await open();
    await click("Confirm your email");
    expect(heading("This link no longer works")).toHaveFocus();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in." })).toHaveAttribute("href", "/login");
    window.sessionStorage.clear();
    const another = screen.getByRole("link", { name: "Request a new link" });
    expect(another).toHaveAttribute("href", "/verify-email?new=1");
    fireEvent.click(another);
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBe("new@example.com");
  });
});

describe("when it does not work out", () => {
  it.each([
    [() => Promise.reject(new TypeError("Failed to fetch")), /could not be reached/],
    [() => Promise.resolve(response(429, { error: { code: "RATE_LIMIT_EXCEEDED" } })), /Wait a minute/],
    [() => Promise.resolve(new Response("oops", { status: 500 })), /was not confirmed/],
  ])("says so and lets the person try again (%#)", async (answer, message) => {
    fetchMock.mockImplementationOnce(answer);
    await open();
    await click("Confirm your email");
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    fetchMock.mockResolvedValueOnce(response(200, { redirect_url: "/onboarding" }));
    await click("Confirm your email");
    expect(nav.replace).toHaveBeenCalledExactlyOnceWith("/onboarding");
  });

  it("tells a page of an earlier release to reload", async () => {
    const answer = oldRoute();
    expect(answer.status).toBe(410);
    expect((await answer.json()).detail.error.message).toBe("Reload this page to confirm your email.");
    expect(answer.headers.has("set-cookie")).toBe(false);
  });
});
