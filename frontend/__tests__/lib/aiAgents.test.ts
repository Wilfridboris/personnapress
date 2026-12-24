import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as copy from "@/lib/aiAgents";
import { AI_AGENTS_HREF } from "@/lib/aiAgentsSwitch";
import { AI_APPS, MCP_SERVER_URL, SIGN_IN_PENDING_LINE, TOKEN_APPS, findTokenApp } from "@/lib/aiApps";
import { APIError } from "@/lib/api";
import { LOGIN_RETURN_PARAM, SIGN_IN_AGAIN_HREF, loginHrefFor, loginReturnPath, withLoginReturn } from "@/lib/loginReturn";
import { accessDisplayStatus, statusEntry } from "@/lib/status";
import type { AgentToken } from "@/lib/types";

const NOW = new Date("2026-12-24T12:00:00Z");
const DAY = 86_400_000;
/** Naive UTC, as the server sends it. */
const at = (days: number) => new Date(NOW.getTime() + days * DAY).toISOString().replace(/\.\d+Z$/, "");

function token(overrides: Partial<AgentToken> = {}): AgentToken {
  return {
    id: "t1",
    name: "Cursor",
    token_prefix: "ppa_k3Jd",
    scope: "draft",
    expires_at: at(60),
    revoked_at: null,
    last_used_at: null,
    created_at: at(-10),
    ...overrides,
  };
}

/** Every string in a value, functions called with sample arguments left out. */
function strings(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.flatMap(strings);
  if (value && typeof value === "object") return Object.values(value).flatMap(strings);
  return [];
}

describe("copy", () => {
  // Snippets are code (functions), so `strings` never reads them.
  const all = [
    ...strings(Object.values(copy)),
    ...strings(AI_APPS),
    SIGN_IN_PENDING_LINE,
    ...copy.revokeConsequences("full"),
    copy.agentsPlanBlockedLine("trial_expired")!,
    copy.agentsPlanBlockedLine("past_due")!,
  ];

  it("reads the app steps and the shared lines", () => {
    expect(all).toContain(copy.FULL_WARNING);
    expect(all.some((s) => s.startsWith("Run this command"))).toBe(true);
    expect(all.length).toBeGreaterThan(40);
  });

  it("has no dash used as punctuation, no exclamation mark and no build marker", () => {
    expect(all.filter((s) => /[\u2013\u2014!]|--/.test(s))).toEqual([]);
    expect(all.filter((s) => /verify at build|\{app\}|\{SERVER_URL\}|TODO/i.test(s))).toEqual([]);
  });

  it("says what a password change and a password reset do to tokens", () => {
    expect(copy.TOKENS_INTRO).toContain("Changing your password keeps your AI apps connected.");
    expect(copy.TOKENS_INTRO).toContain("Resetting it turns off every token.");
  });

  it("names only apps that can connect today outside the not available yet line", () => {
    expect(copy.SECTION_INTRO).toBe(
      "Let Claude Code, Grok Build (Cursor) or another AI app work in PersonPress for you. You decide whether it can publish.",
    );
    const others = all.filter((s) => s !== SIGN_IN_PENDING_LINE);
    // A lone "Claude" and "ChatGPT" are the labels of the two apps held back.
    expect(others.filter((s) => /ChatGPT|Claude(?! Code)/.test(s))).toEqual(["Claude", "ChatGPT"]);
  });

  it("says what no agent can do from one list", () => {
    expect(copy.ACCESS_SHEET[2].items).toEqual([
      "Change your password or billing",
      "Connect or disconnect a platform",
      "Create access tokens",
      "Export your data, or delete a Client or your account",
    ]);
    expect(copy.NEVER_LINE).toBe(
      "No agent can change your password or billing, connect or disconnect a platform, create access tokens, export your data, or delete a Client or your account.",
    );
  });
});

describe("AI apps", () => {
  it("offers the token apps and holds back the ones that sign in", () => {
    expect(TOKEN_APPS.map((a) => a.id)).toEqual(["claude-code", "cursor", "other"]);
    expect(SIGN_IN_PENDING_LINE).toBe(
      "Claude and ChatGPT sign in instead of using a token. That is not available yet.",
    );
    expect(findTokenApp("cursor")?.label).toBe("Grok Build (Cursor)");
    for (const id of ["claude", "nope", undefined, ["cursor"]]) expect(findTokenApp(id)).toBeNull();
  });

  const built = (id: string) => findTokenApp(id)!.tokenSnippets.map((s) => s.build("ppa_x"));

  it("builds the Claude Code command on one line, and the one that removes an old entry", () => {
    expect(built("claude-code")).toEqual([
      `claude mcp add --transport http --scope user personpress ${MCP_SERVER_URL} --header "Authorization: Bearer ppa_x"`,
      "claude mcp remove personpress --scope user",
    ]);
  });

  it("gives any other app the address, the whole header, and its value alone", () => {
    expect(built("other")).toEqual([MCP_SERVER_URL, "Authorization: Bearer ppa_x", "Bearer ppa_x"]);
  });

  it("builds valid Grok Build (Cursor) settings", () => {
    expect(JSON.parse(built("cursor")[0])).toEqual({
      mcpServers: { personpress: { url: MCP_SERVER_URL, headers: { Authorization: "Bearer ppa_x" } } },
    });
    expect(MCP_SERVER_URL).toMatch(/^https?:\/\/[^/]+\/mcp$/);
  });
});

describe("token status and groups", () => {
  it.each([
    [token(), undefined],
    [token({ expires_at: null }), undefined],
    [token({ expires_at: at(7.01) }), undefined],
    [token({ expires_at: at(7) }), "expires_soon"],
    [token({ expires_at: at(0) }), "expired"],
    [token({ expires_at: at(-1), revoked_at: at(-2) }), "revoked"],
  ])("gives case %# its status", (t, key) => {
    expect(accessDisplayStatus(t, NOW)?.key).toBe(key);
    if (key) expect(statusEntry("access", key)).toBeDefined();
  });

  it("keeps a recently expired token in the main list and does not count it", () => {
    const recent = token({ id: "recent", expires_at: at(-1) });
    const old = token({ id: "old", expires_at: at(-31) });
    const revoked = token({ id: "revoked", revoked_at: at(-1) });
    const active = token({ id: "active" });
    const groups = copy.groupAgentTokens([recent, old, revoked, active], NOW);
    expect(groups.current.map((t) => t.id)).toEqual(["recent", "active"]);
    expect(groups.past.map((t) => t.id)).toEqual(["old", "revoked"]);
    expect(groups.active.map((t) => t.id)).toEqual(["active"]);
  });

  it("sums up who has access", () => {
    expect(copy.accessSummary([], NOW)).toBe("No AI app has access yet.");
    expect(copy.accessSummary([token({ revoked_at: at(-1) })], NOW)).toBe("No AI app has access yet.");
    expect(copy.accessSummary([token({ scope: "full" })], NOW)).toBe(
      "1 token has access. 1 can publish without your review.",
    );
    expect(copy.accessSummary([token({ expires_at: "2026-12-28T12:00:00" }), token()], NOW)).toBe(
      "2 tokens have access. Cursor expires on 28 Dec 2026.",
    );
    expect(copy.accessSummary([token({ expires_at: at(1) }), token({ expires_at: at(2) })], NOW)).toBe(
      "2 tokens have access. 2 tokens expire soon.",
    );
  });

  it("says when a token was last used", () => {
    const noon = new Date(2026, 11, 24, 12);
    const local = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();
    expect(copy.lastUsedText(null, noon)).toBe("Not used yet");
    expect(copy.lastUsedText(local(24, 0), noon)).toBe("Last used today");
    expect(copy.lastUsedText(local(23, 1), noon)).toBe("Last used yesterday");
    expect(copy.lastUsedText(local(12, 12), noon)).toBe("Last used 12 Dec 2026");
  });

  it("says when a new token stops working", () => {
    expect(copy.lifetimeLine(90, NOW)).toBe("Expires on 24 Mar 2027.");
    expect(copy.lifetimeLine(null, NOW)).toBe("Works until you revoke it.");
  });
});

describe("nextAccessChange", () => {
  it("is the next moment a token starts to expire soon or expires", () => {
    const next = (...tokens: AgentToken[]) => copy.nextAccessChange(tokens, NOW)?.getTime();
    const inDays = (days: number) => NOW.getTime() + days * DAY;
    expect(next(token({ expires_at: at(60) }))).toBe(inDays(53));
    expect(next(token({ expires_at: at(60) }), token({ expires_at: at(3) }))).toBe(inDays(3));
    expect(next(token({ expires_at: null }), token({ expires_at: at(-1) }), token({ expires_at: at(1), revoked_at: at(-1) }))).toBeUndefined();
  });
});

describe("revokeFailure", () => {
  it.each([
    [new TypeError("Failed to fetch"), "check"],
    [new APIError("x", "NETWORK_ERROR"), "check"],
    [new APIError("x", "UNKNOWN_ERROR", 500), "check"],
    [new APIError("x", "TOKEN_NOT_FOUND", 404), "check"],
    [new APIError("x", "UNKNOWN_ERROR", 404), "refused"],
    [new APIError("x", "INVALID_TOKEN", 401), "sign_in"],
    [new APIError("x", "FORBIDDEN", 403), "refused"],
  ])("case %# is %s", (err, expected) => {
    expect(copy.revokeFailure(err)).toBe(expected);
  });
});

describe("createTokenFailure", () => {
  it.each([
    [new TypeError("Failed to fetch"), "no_response"],
    [new APIError("x", "NETWORK_ERROR"), "no_response"],
    [new APIError("x", "EMAIL_NOT_VERIFIED", 403), "verify_email"],
    [new APIError("x", "SIGN_IN_AGAIN", 403), "sign_in"],
    [new APIError("x", "UNAUTHORIZED", 401), "sign_in"],
    [new APIError("x", "TOKEN_LIMIT_REACHED", 409), "limit"],
    [new APIError("x", "RATE_LIMITED", 429), "rate_limited"],
    [new APIError("x", "UNKNOWN_ERROR", 500), "no_response"],
    [new APIError("x", "UNKNOWN_ERROR", 422), "other"],
  ])("case %# is %s", (err, expected) => {
    expect(copy.createTokenFailure(err)).toBe(expected);
  });
});

describe("login return", () => {
  beforeEach(() => vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true"));
  afterEach(() => vi.unstubAllEnvs());

  it("leads nowhere while the feature is switched off", () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    expect(loginReturnPath("ai-agents")).toBeNull();
    expect(withLoginReturn("/login", "ai-agents")).toBe("/login");
    expect(loginHrefFor(AI_AGENTS_HREF)).toBe("/login");
  });

  it("knows fixed keys only, never a path", () => {
    expect(loginReturnPath("ai-agents")).toBe(AI_AGENTS_HREF);
    for (const key of ["/account/ai-agents", "https://evil.example", "constructor", "", null, undefined]) {
      expect(loginReturnPath(key)).toBeNull();
    }
    const key = new URL(SIGN_IN_AGAIN_HREF, "https://x.example").searchParams.get(LOGIN_RETURN_PARAM);
    expect(loginReturnPath(key)).toBe(AI_AGENTS_HREF);
  });
});
