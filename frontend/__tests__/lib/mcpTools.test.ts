import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { MAX_ACTIVE_TOKENS } from "@/lib/aiAgents";
import { CLIP_MAX_SECONDS, CLIP_MIN_SECONDS } from "@/lib/clipping/clipRange";
import { MCP_LIMITS, MCP_TOOL_GROUPS, mcpTool } from "@/lib/mcpTools";

const FIXTURE = join(__dirname, "..", "..", "..", "shared", "fixtures", "mcp-tools.json");

describe("the app's copy of the MCP tools", () => {
  it("is the shared file made from the server's tool registry", () => {
    const shared = JSON.parse(readFileSync(FIXTURE, "utf-8"));
    expect({ limits: MCP_LIMITS, groups: MCP_TOOL_GROUPS }).toEqual(shared);
  });

  it("agrees with the limit the AI agents page uses", () => {
    expect(MCP_LIMITS.activeTokens).toBe(MAX_ACTIVE_TOKENS);
  });

  it("agrees with the clip lengths of the clip editor", () => {
    expect([MCP_LIMITS.clipMinSeconds, MCP_LIMITS.clipMaxSeconds]).toEqual([CLIP_MIN_SECONDS, CLIP_MAX_SECONDS]);
  });

  it("stops at a tool it does not have", () => {
    expect(mcpTool("publish_campaign").level).toBe("full");
    expect(() => mcpTool("publish_everything")).toThrow(/publish_everything/);
  });
});
