import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as copy from "@/lib/aiAgents";
import { AI_AGENTS_HREF } from "@/lib/aiAgentsSwitch";
import { AI_APPS, MCP_SERVER_URL, READY_APPS, appSteps, findReadyApp, notYetLine, type AiApp } from "@/lib/aiApps";
import { AI_APP_IDS, type AiAppId } from "@/lib/aiAppIds";
import { APIError } from "@/lib/api";
import { LOGIN_RETURN_PARAM, loginHrefFor, loginReturnPath, signInAgainHref, withLoginReturn } from "@/lib/loginReturn";
import { accessDisplayStatus, statusEntry } from "@/lib/status";
import type { AgentToken, ConnectedApp } from "@/lib/types";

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

function app(overrides: Partial<ConnectedApp> = {}): ConnectedApp {
  return {
    id: "a1",
    name: "ChatGPT",
    redirect: { kind: "web", host: "chatgpt.com" },
    scope: "draft",
    created_at: at(-10),
    last_used_at: null,
    expired: false,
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
    ...copy.revokeConsequences("full"),
    ...copy.disconnectConsequences("full"),
    ...(["sign_in", "other_account", "unconfirmed", "refused"] as const).map((f) => copy.disconnectMessage(f, "ChatGPT")),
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
    expect(copy.TOKENS_INTRO).toContain("Resetting it ends their access.");
  });

  it("names every app that can connect, and says of none that it cannot", () => {
    expect(copy.SECTION_INTRO).toBe(
      "Let Claude, ChatGPT, Claude Code, Grok Build (Cursor) or another AI app work in PersonPress for you. You decide whether it can publish.",
    );
    expect(copy.SIGN_IN_PENDING_LINE).toBeNull();
    expect(all.filter((s) => /not available yet/.test(s))).toEqual([]);
  });

  it("lists what Draft only does", () => {
    expect(copy.ACCESS_SHEET[0].items).toEqual([
      "See your Clients, content, articles and results",
      "Add a Client and update a brand voice",
      "Write Campaigns, week plans and hidden articles, and add images and video",
      "Transcribe your recordings, and find and edit clips",
      "Edit a Campaign that needs review and is not scheduled",
    ]);
  });

  it("says what no agent can do from one list", () => {
    expect(copy.ACCESS_SHEET[2].items).toEqual([
      "Change your password or billing",
      "Connect or disconnect a platform",
      "Create access tokens",
      "Download your account export, or delete a Client or your account",
    ]);
    expect(copy.NEVER_LINE).toBe(
      "No agent can change your password or billing, connect or disconnect a platform, create access tokens, download your account export, or delete a Client or your account.",
    );
  });
});

describe("what people are warned about", () => {
  it("says what Full access reaches, short enough to read", () => {
    for (const part of [/publish and schedule posts/, /GitHub repository/, /change or cancel/, /put articles live on your site, now or at a set time/, /approved or scheduled/, /live articles and hide them/]) {
      expect(copy.FULL_WARNING).toMatch(part);
    }
    copy.FULL_WARNING.split(/(?<=\.) /).forEach((s) => expect(s.split(" ").length, s).toBeLessThanOrEqual(30));
  });

  it("says next to the list of what no agent can do that it can read, under its maker's terms", () => {
    expect(copy.ACCESS_SHEET_NOTE.startsWith(copy.APP_READS_LINE)).toBe(true);
    expect(copy.APP_READS_LINE).toMatch(/can read what is in your account.*maker's terms/);
  });
});

const stepsOf = (id: AiAppId) => appSteps(findReadyApp(id)!)!;

describe("AI apps", () => {
  it("has a return key for every app of the list, and no other", () => {
    expect(AI_APPS.map((app) => app.id)).toEqual([...AI_APP_IDS]);
  });

  it("counts an empty list of steps as none", () => {
    const [claude] = AI_APPS;
    const chatgpt = { ...AI_APPS[1], steps: undefined } as AiApp;
    const empty = { ...claude, steps: [] } as AiApp;
    const ready = { ...claude, steps: [{ text: "Sign in." }] } as AiApp;
    expect(appSteps(empty)).toBeNull();
    expect(appSteps(ready)).toHaveLength(1);
    expect(notYetLine([empty])).toBe("Claude signs in to PersonPress instead of using a token. That is not available yet.");
    expect(notYetLine([ready, chatgpt])).toBe(
      "ChatGPT signs in to PersonPress instead of using a token. That is not available yet.",
    );
    expect(notYetLine([ready])).toBeNull();
  });

  it("tells people of a terminal app what fits a terminal", () => {
    const steps = stepsOf("claude-code").map((s) => s.text);
    expect(steps[0]).toMatch(/in a terminal, not inside Claude Code/);
    expect(steps[1]).toMatch(/^Type claude in the terminal/);
    expect(steps[2]).toMatch(/^Type \/mcp, choose personpress/);
    expect(copy.TOKEN_SAFETY_LINE).not.toMatch(/settings/);
  });

  it("says how to make the settings file of Grok Build (Cursor) and where to check it", () => {
    const steps = stepsOf("cursor");
    const text = steps.map((s) => s.text).join(" ");
    expect(text).toMatch(/hides it.*create it.*mcp\.json.*or create it.*Customize.*personpress is turned on/);
    expect(steps[1].snippets![0].hint).toMatch(/already lists servers/);
  });

  it("offers every app, and knows it by its id only", () => {
    expect(READY_APPS.map((a) => a.id)).toEqual([...AI_APP_IDS]);
    expect(findReadyApp("cursor")?.label).toBe("Grok Build (Cursor)");
    for (const id of ["nope", undefined, ["cursor"], "__proto__"]) expect(findReadyApp(id)).toBeNull();
  });

  const SIGN_IN = ["claude", "chatgpt", "claude-code", "cursor"] as const;

  it.each(SIGN_IN)("connects %s with the server address and a sign-in, and no token", (id) => {
    const app = findReadyApp(id)!;
    expect(app.method).toBe("sign_in");
    expect(app.guideUrl).toMatch(/^https:\/\//);
    const steps = stepsOf(id);
    const snippets = steps.flatMap((s) => s.snippets ?? []).map((s) => s.build("ppa_x"));
    expect(snippets.filter((s) => s.includes(MCP_SERVER_URL))).toHaveLength(1);
    expect(JSON.stringify([steps, snippets])).not.toMatch(/ppa_x|bearer|authorization|token/i);
    expect(steps.some((s) => s.createToken)).toBe(false);
    // The person has to know that PersonPress opens, and to end with a check.
    expect(steps.filter((s) => /PersonPress opens in your browser\. .*select Allow\./.test(s.text))).toHaveLength(1);
    expect(steps.at(-1)!.text).toMatch(/^Ask .* to list your PersonPress Clients\./);
  });

  it("gives ChatGPT's form a description to paste", () => {
    const [step] = stepsOf("chatgpt").filter((s) => s.text.includes("description"));
    expect(step.snippets!.map((s) => [s.label, s.build("ppa_x")])).toEqual([
      ["Description", expect.stringMatching(/PersonPress\.$/)],
      ["Server URL", MCP_SERVER_URL],
    ]);
  });

  it("says where to look when Grok Build does not ask", () => {
    expect(stepsOf("cursor").at(-2)!.text).toMatch(/If it does not ask, open the Output panel .* select MCP Logs/);
  });

  it("lets another app sign in, or use a token", () => {
    const steps = stepsOf("other");
    expect(steps[1].text).toMatch(/lets you sign in, you do not need a token.*select Allow\./);
    expect(steps[2]).toMatchObject({ createToken: true });
  });

  const built = (id: AiAppId) => {
    const app = findReadyApp(id)!;
    const snippets = app.method === "token" ? app.tokenSnippets : stepsOf(id).flatMap((s) => s.snippets ?? []);
    return snippets.map((s) => s.build("ppa_x"));
  };

  it("builds the Claude Code command on one line, and the one that removes an old entry", () => {
    expect(built("claude-code")).toEqual([
      `claude mcp add --transport http --scope user personpress ${MCP_SERVER_URL}`,
      "claude mcp remove personpress --scope user",
    ]);
  });

  it("gives any other app the address, the whole header, and its value alone", () => {
    expect(built("other")).toEqual([MCP_SERVER_URL, "Authorization: Bearer ppa_x", "Bearer ppa_x"]);
  });

  it("builds valid Grok Build (Cursor) settings", () => {
    expect(JSON.parse(built("cursor")[0])).toEqual({
      mcpServers: { personpress: { url: MCP_SERVER_URL } },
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

  it("counts apps that signed in next to tokens, and leaves out expired ones", () => {
    const sum = (tokens: AgentToken[], apps: ConnectedApp[]) => copy.accessSummary(tokens, apps, NOW);
    expect(sum([], [app()])).toBe("1 app has access.");
    expect(sum([token()], [app({ scope: "full" }), app(), app({ expired: true, scope: "full" })])).toBe(
      "2 apps and 1 token have access. 1 can publish without your review.",
    );
    expect(sum([token({ scope: "full" })], [app({ scope: "full" })])).toBe(
      "1 app and 1 token have access. 2 can publish without your review.",
    );
  });

  it("sums up who has access", () => {
    expect(copy.accessSummary([], [], NOW)).toBe("No AI app has access yet.");
    expect(copy.accessSummary([token({ revoked_at: at(-1) })], [app({ expired: true })], NOW)).toBe("No AI app has access yet.");
    expect(copy.accessSummary([token({ scope: "full" })], [], NOW)).toBe(
      "1 token has access. 1 can publish without your review.",
    );
    expect(copy.accessSummary([token({ expires_at: "2026-12-28T12:00:00" }), token()], [], NOW)).toBe(
      "2 tokens have access. Cursor expires on 28 Dec 2026.",
    );
    expect(copy.accessSummary([token({ expires_at: at(1) }), token({ expires_at: at(2) })], [], NOW)).toBe(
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
    const key = new URL(signInAgainHref(null), "https://x.example").searchParams.get(LOGIN_RETURN_PARAM);
    expect(loginReturnPath(key)).toBe(AI_AGENTS_HREF);
  });
});

describe("disconnecting an app", () => {
  it("says what happens, with scheduled posts for Full access only, and never that it is final", () => {
    expect(copy.disconnectConsequences("draft")).toEqual([
      "It loses access right away.",
      "Everything it made stays in PersonPress.",
      "Your connected platforms do not change.",
    ]);
    expect(copy.disconnectConsequences("full")).toHaveLength(4);
    expect(copy.disconnectConsequences("full")[3]).toMatch(/^Posts and articles already scheduled will still go out\..*the article in Blog/);
  });

  it.each([
    [new APIError("x", "UNAUTHORIZED", 401), "sign_in"],
    [new APIError("x", "APP_NOT_FOUND", 404), "other_account"],
    [new APIError("x", "RATE_LIMITED", 429), "refused"],
    [new APIError("x", "INTERNAL", 500), "unconfirmed"],
    [new TypeError("Failed to fetch"), "unconfirmed"],
  ])("reads failure %# as %s", (err, reason) => expect(copy.disconnectFailure(err)).toBe(reason));

  it("says where an app sends the browser back to", () => {
    expect(copy.sendsBackText({ kind: "web", host: "chatgpt.com" })).toBe("Sends you back to chatgpt.com");
    expect(copy.sendsBackText({ kind: "computer", host: "localhost:41" })).toBe("Sends you back to an app on this computer");
    expect(copy.sendsBackText({ kind: "app", host: "cursor" })).toBe("Sends you back to an app on this device (cursor)");
  });
});
