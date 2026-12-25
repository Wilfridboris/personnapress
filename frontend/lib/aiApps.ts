/**
 * The AI apps people can connect, one entry each. How an app connects is data:
 * when an app moves from a token to signing in, only its entry changes.
 */
import type { AiAppId } from "@/lib/aiAppIds";
import { API_ORIGIN } from "@/lib/apiOrigin";
import { BRAND_NAME } from "@/lib/brand";

export type { AiAppId } from "@/lib/aiAppIds";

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

interface AiAppBase {
  id: AiAppId;
  label: string;
  /** What the app asks for before it can connect. The public pages show it. */
  needs?: string;
  /** The maker's plan it takes, to end a sentence that starts with the app's name. */
  plan?: string;
  /** The maker's own guide. The steps and `needs` were checked against it. */
  guideUrl?: string;
}

/** Signs in to the account; needs no token. Its steps arrive with the consent screen. */
export interface SignInAiApp extends AiAppBase {
  method: "sign_in";
  /** Without steps the app cannot connect yet, and the public pages say so. */
  steps?: AiAppStep[];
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

// Checked 2026-12-24 against https://docs.grok.com/build/agents-window/mcp. The
// address is right: since the maker renamed Cursor to Grok Build,
// cursor.com/docs/mcp sends readers there. The file kept its old name.
const CURSOR_SETTINGS: AiAppSnippet = {
  label: `Settings for ${CURSOR_NAME}`,
  hint: "The file is .cursor/mcp.json in your home folder. If it already lists servers, add only the personpress part inside mcpServers, with a comma between the servers. If personpress is already there, change its Authorization value.",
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
  {
    id: "claude",
    label: "Claude",
    method: "sign_in",
    // Checked 2026-12-24.
    plan: "works on every plan",
    needs: "Works on every plan. The free plan allows one custom connector. On a Team or Enterprise plan, an Owner adds it first.",
    guideUrl: "https://claude.com/docs/connectors/custom/add-unlisted",
  },
  {
    id: "chatgpt",
    label: "ChatGPT",
    method: "sign_in",
    // Checked 2026-12-24.
    plan: "needs a Business, Enterprise or Edu workspace",
    needs: "Needs a Business, Enterprise or Edu workspace, on the web. An admin or owner adds it, or lets others add it on Enterprise and Edu.",
    guideUrl: "https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt",
  },
  {
    id: "claude-code",
    label: "Claude Code",
    // The shared settings: https://code.claude.com/docs/en/desktop and /vs-code-settings, checked 2026-12-24.
    needs: "You set it up in a terminal, so the claude command has to be installed. The desktop app and the VS Code extension on the same computer then use the same connection.",
    guideUrl: "https://code.claude.com/docs/en/mcp",
    method: "token",
    tokenName: "Claude Code",
    tokenSnippets: CLAUDE_CODE_SNIPPETS,
    steps: [
      CREATE_TOKEN_STEP,
      {
        text: `Run this command in a terminal, not inside Claude Code, with your token in place of ${TOKEN_PLACEHOLDER}.`,
        snippets: CLAUDE_CODE_SNIPPETS,
      },
      { text: "Type claude in the terminal and press Enter to start Claude Code. If it was already open, close it first." },
      checkStep("Claude Code"),
    ],
  },
  {
    // 35-5 makes this a sign-in app: it ignores a token header when the server offers sign-in.
    id: "cursor",
    label: CURSOR_NAME,
    needs: "Works in the desktop app, through its MCP settings file.",
    guideUrl: "https://docs.grok.com/build/agents-window/mcp",
    method: "token",
    tokenName: CURSOR_NAME,
    tokenSnippets: [CURSOR_SETTINGS],
    steps: [
      CREATE_TOKEN_STEP,
      {
        text: "Open your home folder, then the folder .cursor in it. A Mac hides it: press Command, Shift and the period key in Finder to see it. If the folder is not there, create it.",
      },
      {
        text: `Open the file mcp.json in that folder with a text editor, or create it. Paste this into it, with your token in place of ${TOKEN_PLACEHOLDER}, and save it.`,
        snippets: [CURSOR_SETTINGS],
      },
      { text: `Restart ${CURSOR_NAME}. Then open Customize in the sidebar and check that personpress is turned on.` },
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

/** "a, b and c" */
export function joinNames(names: readonly string[]): string {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** An app's name by id, for sentences on the public pages. */
export function appLabel(id: AiAppId): string {
  return AI_APPS.find((app) => app.id === id)!.label;
}

/** The steps to connect an app, or null while it cannot connect yet. */
export function appSteps(app: AiApp): readonly AiAppStep[] | null {
  return app.steps?.length ? app.steps : null;
}

/** Which of these apps cannot connect yet, and why, or null when all of them can. */
export function notYetLine(apps: readonly AiApp[]): string | null {
  const names = apps.filter((app) => !appSteps(app)).map((app) => app.label);
  if (names.length === 0) return null;
  return `${joinNames(names)} ${names.length === 1 ? "signs" : "sign"} in to ${BRAND_NAME} instead of using a token. That is not available yet.`;
}

/** The app `?app=` names, when it can connect today. */
export function findTokenApp(id: unknown): TokenAiApp | null {
  return TOKEN_APPS.find((app) => app.id === id) ?? null;
}
