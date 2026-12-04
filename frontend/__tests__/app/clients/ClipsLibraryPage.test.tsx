import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactElement } from "react";

let mockSession: string | undefined = "token";
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (name === "session" && mockSession ? { value: mockSession } : undefined),
  }),
}));
const redirect = vi.fn((url: string) => {
  throw new Error(`redirect ${url}`);
});
vi.mock("next/navigation", () => ({
  redirect: (url: string) => redirect(url),
}));
vi.mock("@/components/clipping/library/ClipsLibrary", () => ({
  ClipsLibrary: () => null,
}));

import ClipsLibraryPage from "@/app/(app)/clients/[id]/clips/page";

type PageProps = Parameters<typeof ClipsLibraryPage>[0];

async function renderPage(search: Awaited<PageProps["searchParams"]>) {
  const element = (await ClipsLibraryPage({
    params: Promise.resolve({ id: "c1" }),
    searchParams: Promise.resolve(search),
  })) as ReactElement<{ clientId: string; focusOpenRecording: boolean }>;
  return element.props;
}

beforeEach(() => {
  mockSession = "token";
  redirect.mockClear();
});

describe("Clips library page", () => {
  it("asks the library to focus the open-recording control for ?open=1", async () => {
    const props = await renderPage({ open: "1" });
    expect(props.clientId).toBe("c1");
    expect(props.focusOpenRecording).toBe(true);
  });

  it.each([[{}], [{ open: "0" }], [{ open: ["1", "1"] }]])("does not for %j", async (search) => {
    const props = await renderPage(search);
    expect(props.focusOpenRecording).toBe(false);
  });

  it("sends a signed-out visitor to log in", async () => {
    mockSession = undefined;
    await expect(renderPage({ open: "1" })).rejects.toThrow("redirect /login");
  });
});
