/**
 * What an agent can do and the limits it works within, for the public MCP
 * pages. The site is built from this folder alone, so the app has its own copy
 * of `shared/fixtures/mcp-tools.json`, the file made from the server's tool
 * registry. `__tests__/lib/mcpTools.test.ts` fails when the two differ.
 */
import data from "@/lib/mcpTools.json";
import type { AgentTokenScope } from "@/lib/types";

export interface McpTool {
  name: string;
  title: string;
  level: AgentTokenScope;
  /** What it does, in words for the person who uses the agent. */
  sentence: string;
}

export interface McpToolGroup {
  id: string;
  title: string;
  tools: McpTool[];
}

export const MCP_TOOL_GROUPS = data.groups as readonly McpToolGroup[];
export const MCP_LIMITS = data.limits;

const TOOLS = new Map(MCP_TOOL_GROUPS.flatMap((group) => group.tools.map((tool) => [tool.name, tool] as const)));

/** A tool by name. Throws for a name the data does not have, so no page is built that promises a missing tool. */
export function mcpTool(name: string): McpTool {
  const tool = TOOLS.get(name);
  if (!tool) throw new Error(`lib/mcpTools.json has no tool "${name}". Correct the name, or refresh the file.`);
  return tool;
}
