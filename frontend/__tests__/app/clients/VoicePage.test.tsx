/** The voice page maps `?mode=questionnaire` to `initialMode`; anything else is ignored. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactElement } from "react";

const voiceSetupPage = vi.hoisted(() => vi.fn(() => null));
vi.mock("@/components/clients/VoiceSetupPage", () => ({ VoiceSetupPage: voiceSetupPage }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "session" ? { value: "s" } : undefined) }),
}));
vi.mock("next/navigation", () => ({
  notFound: vi.fn(() => {
    throw new Error("notFound");
  }),
  redirect: vi.fn(() => {
    throw new Error("redirect");
  }),
}));

const CLIENT = { id: "client-abc", name: "Acme", brand_voice_profile: null, job_id: null };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => CLIENT })));
});

async function initialModeFor(mode: string | string[] | undefined) {
  const { default: VoicePage } = await import("@/app/(app)/clients/[id]/voice/page");
  const element = (await VoicePage({
    params: Promise.resolve({ id: "client-abc" }),
    searchParams: Promise.resolve(mode === undefined ? {} : { mode }),
  })) as ReactElement<{ initialMode?: string; client: unknown }>;
  expect(element.props.client).toEqual(CLIENT);
  return element.props.initialMode;
}

describe("VoicePage mode mapping", () => {
  it("passes questionnaire for mode=questionnaire", async () => {
    expect(await initialModeFor("questionnaire")).toBe("questionnaire");
  });

  it.each([[undefined], ["upload"], ["Questionnaire"], [["questionnaire", "upload"]]])(
    "passes nothing for %j",
    async (mode) => {
      expect(await initialModeFor(mode)).toBeUndefined();
    },
  );
});
