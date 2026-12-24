// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => vi.resetModules());
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("the API origin", () => {
  it.each(["https://api.example.com", "https://api.example.com/"])("%s gives one MCP and one API address", async (url) => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", url);
    const { MCP_SERVER_URL } = await import("@/lib/aiApps");
    expect(MCP_SERVER_URL).toBe("https://api.example.com/mcp");

    const fetchMock = vi.fn(async () => Response.json({ items: [] }));
    vi.stubGlobal("fetch", fetchMock);
    const { agentTokensApi } = await import("@/lib/api");
    await agentTokensApi.list();
    expect(fetchMock).toHaveBeenCalledWith("https://api.example.com/api/v1/account/agent-tokens", expect.anything());
  });

  it("stops a production build that has the feature on and no address", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
    await expect(import("@/lib/aiApps")).rejects.toThrow("NEXT_PUBLIC_API_URL is required");
  });

  it.each([
    ["production", "false"],
    ["development", "true"],
  ])("falls back to localhost in %s with the switch %s", async (env, enabled) => {
    vi.stubEnv("NODE_ENV", env);
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", enabled);
    expect((await import("@/lib/aiApps")).MCP_SERVER_URL).toBe("http://localhost:8000/mcp");
  });
});
