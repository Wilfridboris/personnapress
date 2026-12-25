/**
 * Off until the MCP server is switched on in production: the Account section
 * is hidden and the page is a 404. Built into the bundle, so a change needs a
 * new build. A file of its own, so `proxy.ts` can read it without the copy.
 */
export function aiAgentsEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AI_AGENTS_ENABLED === "true";
}

export const AI_AGENTS_HREF = "/account/ai-agents";
/** The public page and the setup guide. Both are a 404 while the switch is off. */
export const MCP_PAGE_HREF = "/mcp-server";
export const MCP_GUIDE_HREF = "/mcp-server/docs";

/**
 * Ends a sentence that promises approval. Full access is the one exception to
 * that promise, and it exists only while the switch is on.
 */
export const UNLESS_FULL_ACCESS = aiAgentsEnabled() ? ", unless you give an AI agent Full access" : "";
