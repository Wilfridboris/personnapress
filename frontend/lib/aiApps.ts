/**
 * The AI apps people can connect, one entry each. How an app connects is data:
 * when an app moves from a token to signing in, only its entry changes.
 */
import { API_ORIGIN } from "@/lib/apiOrigin";
import { BRAND_NAME } from "@/lib/brand";

/**
 * The editor's name wherever people read it. Its maker renamed Cursor to Grok
 * Build on 30 Nov 2026; its settings file is still `.cursor/mcp.json`.
 */
const CURSOR_NAME = "Grok Build (Cursor)";

/** Must equal the backend's MCP_RESOURCE_URL. */
export const MCP_SERVER_URL = `${API_ORIGIN}/mcp`;

/** Stands for the token in every snippet shown before a token exists. */
export const TOKEN_PLACEHOLDER = "YOUR_TOKEN";

export interface AiAppSnippet {
  label: string;
  hint?: string;
  /** The text to copy, with this token in it. */
  build: (token: string) => string;
}

export interface AiAppStep {
  text: string;
  /** Shows the "Create access token" button in this step. */
  createToken?: boolean;
  snippets?: readonly AiAppSnippet[];
}

export type AiAppId = "claude" | "chatgpt" | "claude-code" | "cursor" | "other";

interface AiAppBase {
  id: AiAppId;
  label: string;
}

/** Signs in to the account; needs no token. Its steps arrive with the consent screen. */
export interface SignInAiApp extends AiAppBase {
  method: "sign_in";
}

export interface TokenAiApp extends AiAppBase {
  method: "token";
  steps: AiAppStep[];
  /** What the token goes into, shown filled in next to a new token. */
  tokenSnippets: readonly AiAppSnippet[];
  /** Prefills the token's name; empty when the label is not an app's name. */
  tokenName: string;
}

export type AiApp = SignInAiApp | TokenAiApp;

const CREATE_TOKEN_STEP: AiAppStep = {
  text: "Create an access token. You will see it once.",
  createToken: true,
};

function checkStep(app: string): AiAppStep {
  return {
    text: `Ask ${app} to list your ${BRAND_NAME} Clients. If it names them, you are connected.`,
  };
}

// https://code.claude.com/docs/en/mcp, checked 2026-12-24. `--scope user`: the
// default scope works only in the folder where the command ran. `--header`
// takes several values, so it stays last.
const CLAUDE_CODE_COMMAND: AiAppSnippet = {
  label: "Command for Claude Code",
  build: (token) =>
    `claude mcp add --transport http --scope user personpress ${MCP_SERVER_URL} --header "Authorization: Bearer ${token}"`,
};

// `claude mcp add` refuses a name that is already there. Checked against
// `claude mcp remove --help`, 2026-12-24.
const CLAUDE_CODE_REMOVE: AiAppSnippet = {
  label: "Command to remove an old entry",
  hint: "Only if Claude Code already has personpress: run this first, then the command above.",
  build: () => "claude mcp remove personpress --scope user",
};
const CLAUDE_CODE_SNIPPETS = [CLAUDE_CODE_COMMAND, CLAUDE_CODE_REMOVE];

// https://docs.grok.com/build/agents-window/mcp (where cursor.com/docs/mcp
// now leads), checked 2026-12-24.
const CURSOR_SETTINGS: AiAppSnippet = {
  label: `Settings for ${CURSOR_NAME}`,
  hint: `The file is .cursor/mcp.json in your home folder. If it already lists servers, add personpress next to them. If personpress is already there, change its Authorization value. Then restart the app.`,
  build: (token) =>
    JSON.stringify(
      {
        mcpServers: {
          personpress: { url: MCP_SERVER_URL, headers: { Authorization: `Bearer ${token}` } },
        },
      },
      null,
      2,
    ),
};

/** For any app without steps of its own: what its settings can ask for. */
export const ANY_APP_SNIPPETS: readonly AiAppSnippet[] = [
  { label: "Server URL", build: () => MCP_SERVER_URL },
  { label: "Authorization header", build: (token) => `Authorization: Bearer ${token}` },
  {
    label: "Header value",
    hint: "For an app with two fields. The header name is Authorization, and this is its value.",
    build: (token) => `Bearer ${token}`,
  },
];

export const AI_APPS: readonly AiApp[] = [
  { id: "claude", label: "Claude", method: "sign_in" },
  { id: "chatgpt", label: "ChatGPT", method: "sign_in" },
  {
    id: "claude-code",
    label: "Claude Code",
    method: "token",
    tokenName: "Claude Code",
    tokenSnippets: CLAUDE_CODE_SNIPPETS,
    steps: [
      CREATE_TOKEN_STEP,
      {
        text: `Run this command in your terminal, with your token in place of ${TOKEN_PLACEHOLDER}.`,
        snippets: CLAUDE_CODE_SNIPPETS,
      },
      checkStep("Claude Code"),
    ],
  },
  {
    // 35-5 makes this a sign-in app: it ignores a token header when the server offers sign-in.
    id: "cursor",
    label: CURSOR_NAME,
    method: "token",
    tokenName: CURSOR_NAME,
    tokenSnippets: [CURSOR_SETTINGS],
    steps: [
      CREATE_TOKEN_STEP,
      {
        text: `Add this to the MCP settings file of ${CURSOR_NAME}, with your token in place of ${TOKEN_PLACEHOLDER}.`,
        snippets: [CURSOR_SETTINGS],
      },
      checkStep(CURSOR_NAME),
    ],
  },
  {
    id: "other",
    label: "Another app",
    method: "token",
    tokenName: "",
    tokenSnippets: ANY_APP_SNIPPETS,
    steps: [
      { text: "Your app needs to support remote MCP servers. Look for that name in its settings." },
      {
        text: `If it asks for a header, create a token. Add the server URL and the header, with your token in place of ${TOKEN_PLACEHOLDER}.`,
        createToken: true,
        snippets: ANY_APP_SNIPPETS,
      },
      checkStep("your app"),
    ],
  },
];

/** The apps that can connect today. */
export const TOKEN_APPS: readonly TokenAiApp[] = AI_APPS.filter((app): app is TokenAiApp => app.method === "token");

/** "Claude Code, Grok Build (Cursor)": the named apps that can connect today. */
export const TOKEN_APP_NAMES = TOKEN_APPS.filter((app) => app.tokenName).map((app) => app.label).join(", ");

const SIGN_IN_NAMES = AI_APPS.filter((app) => app.method === "sign_in").map((app) => app.label);

/** Shown until signing in is available (35-5). */
export const SIGN_IN_PENDING_LINE = `${SIGN_IN_NAMES.join(" and ")} sign in instead of using a token. That is not available yet.`;

/** The app `?app=` names, when it can connect today. */
export function findTokenApp(id: unknown): TokenAiApp | null {
  return TOKEN_APPS.find((app) => app.id === id) ?? null;
}
