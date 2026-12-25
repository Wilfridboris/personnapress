import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import AiAgentsPage from "@/app/(app)/account/ai-agents/page";
import AiAgentsLoading from "@/app/(app)/account/ai-agents/loading";

const session = vi.hoisted(() => ({ value: "jwt" as string | undefined }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => (session.value ? { value: session.value } : undefined) }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NOT_FOUND");
  },
  redirect: (path: string) => {
    throw new Error(`REDIRECT ${path}`);
  },
}));
vi.mock("@/app/(app)/account/ai-agents/AiAgentsClient", () => ({
  AiAgentsClient: ({ initialApp }: { initialApp: string | null }) => <p>app: {String(initialApp)}</p>,
}));

const open = (app?: string | string[]) => AiAgentsPage({ searchParams: Promise.resolve({ app }) });

beforeEach(() => {
  session.value = "jwt";
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
});
afterEach(() => vi.unstubAllEnvs());

describe("/account/ai-agents", () => {
  it.each(["", "false", "TRUE"])("is not found while the switch is %j", async (value) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", value);
    await expect(open()).rejects.toThrow("NOT_FOUND");
  });

  it("needs a session", async () => {
    session.value = undefined;
    await expect(open()).rejects.toThrow(/^REDIRECT \/login\?next=ai-agents$/);
    await expect(open("cursor")).rejects.toThrow(/^REDIRECT \/login\?next=ai-agents-cursor$/);
    await expect(open("//evil.example")).rejects.toThrow(/^REDIRECT \/login\?next=ai-agents$/);
  });

  it.each([
    ["cursor", "cursor"],
    ["claude", "claude"],
    ["nope", "null"],
    ["<script>", "null"],
    [["cursor", "other"], "null"],
    [undefined, "null"],
  ])("?app=%s preselects %s", async (app, expected) => {
    render(await open(app));
    expect(screen.getByText(`app: ${expected}`)).toBeInTheDocument();
  });

  it("has its own loading state", () => {
    render(<AiAgentsLoading />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading AI agents");
  });
});
