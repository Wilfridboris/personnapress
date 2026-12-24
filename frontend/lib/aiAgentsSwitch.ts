/**
 * Off until the MCP server is switched on in production: the Account section
 * is hidden and the page is a 404. Built into the bundle, so a change needs a
 * new build. A file of its own, so `proxy.ts` can read it without the copy.
 */
export function aiAgentsEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AI_AGENTS_ENABLED === "true";
}

export const AI_AGENTS_HREF = "/account/ai-agents";
