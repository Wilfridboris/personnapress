import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import PrivacyPage from "@/app/(public)/privacy/page";
import TermsPage from "@/app/(public)/terms/page";

const cases = [
  { name: "Terms", Page: TermsPage, text: /responsible for what an agent you connect does/ },
  { name: "Privacy", Page: PrivacyPage, text: /that app can read the content of your account/ },
];

describe("AI agents in the legal pages", () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each(cases)("$name names AI agents once the feature is on", ({ Page, text }) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
    render(<Page />);
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it.each(cases)("$name says nothing about agents while it is off", ({ Page }) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "");
    const { container } = render(<Page />);
    expect(container.textContent).not.toMatch(/AI agent|access key|Draft only/i);
  });
});
