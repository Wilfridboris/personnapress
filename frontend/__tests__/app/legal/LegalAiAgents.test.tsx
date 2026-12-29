import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import PrivacyPage from "@/app/(public)/privacy/page";
import TermsPage from "@/app/(public)/terms/page";
import { REQUEST_SECONDS, SIGN_IN_SECONDS, SIGN_UP_SECONDS } from "@/lib/loginReturn";

const cases = [
  { name: "Terms", Page: TermsPage, text: /responsible for what an agent you connect does/, on: "25 December 2026", off: "July 2026" },
  { name: "Privacy", Page: PrivacyPage, text: /that app can read the content of your account/, on: "29 December 2026", off: "29 December 2026" },
];

describe("AI agents in the legal pages", () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each(cases)("$name names AI agents once the feature is on", ({ Page, text, on }) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
    render(<Page />);
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getByText(`Effective date: ${on}`)).toBeInTheDocument();
  });

  it("Privacy says what is kept of an app that signs in, how long, and names both cookies", () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
    const { container } = render(<PrivacyPage />);
    const text = container.textContent!.replace(/\s+/g, " ");
    // The times are compared with the server's in backend/tests/mcp/test_sign_in_rules.py.
    expect(text).toContain(
      "When you connect an AI app by signing in, we store the name the app gives itself, the addresses it sends you back to, the access level you choose, when you connected it, last used it and disconnected it, and hashed keys. We delete this 30 days after you disconnect the app, or after about four months without use. The app's own registration, with its name and addresses, stays until 30 days after we delete the last person's connection to it, or 90 days if nobody connected it. Each sign-in request is deleted after about a day.",
    );
    // The person names a token; an app names itself.
    expect(text).toContain(
      "For each access token you create, we store the name and access level you choose, a hashed access key and its first characters, when you created it, when it expires or was revoked, and when it was last used.",
    );
    expect(REQUEST_SECONDS).toBe(600);
    expect(text).toContain("(oauth_request, httpOnly, 10-minute expiry)");
    expect([SIGN_IN_SECONDS, SIGN_UP_SECONDS]).toEqual([600, 7200]);
    expect(text).toContain("(login_return, httpOnly, expires after 10 minutes, or 2 hours when you sign up)");
  });

  it("Privacy says when a posted video is deleted (Story 36-9)", () => {
    const { container } = render(<PrivacyPage />);
    const text = container.textContent!.replace(/\s+/g, " ");
    expect(text).toContain(
      "Videos you upload are deleted from our storage 7 days after they are posted everywhere you chose. When a posted video was made from a clip, the finished export of that clip is deleted too. A clip you have not posted yet is kept. This does not change the posts on your social accounts.",
    );
    expect(text).toContain("Except for videos you have posted, your data is retained for the lifetime of your account.");
  });

  it.each(cases)("$name says nothing about agents while it is off", ({ Page, off }) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "");
    const { container } = render(<Page />);
    expect(container.textContent).not.toMatch(/AI agent|AI app|access key|Draft only|oauth_request|login_return/i);
    expect(container.textContent).toContain(`Effective date: ${off}`);
  });
});
