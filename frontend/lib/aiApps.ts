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

/** Signs in to the account on the consent page (35-5); needs no token. */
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

function checkStep(app: string): AiAppStep {
  return {
    text: `Ask ${app} to list your ${BRAND_NAME} Clients. If it names them, you are connected.`,
  };
}

const SERVER_URL: AiAppSnippet = { label: "Server URL", build: () => MCP_SERVER_URL };

/** What the browser shows next. The person sees the consent page, whatever the app. */
const ALLOW = `${BRAND_NAME} opens in your browser. Log in if it asks, choose what the agent can do and select Allow.`;

// ChatGPT's form has a field for it. The first page below calls it optional.
const CHATGPT_DESCRIPTION: AiAppSnippet = {
  label: "Description",
  hint: "Optional.",
  build: () => `Writes, schedules and checks posts and articles for your Clients in ${BRAND_NAME}.`,
};

// https://code.claude.com/docs/en/mcp, checked 2026-12-24. `--scope user`: the
// default scope works only in the folder where the command ran.
const CLAUDE_CODE_COMMAND: AiAppSnippet = {
  label: "Command for Claude Code",
  build: () => `claude mcp add --transport http --scope user personpress ${MCP_SERVER_URL}`,
};

// `claude mcp add` refuses a name that is already there. Checked against
// `claude mcp remove --help`, 2026-12-24.
const CLAUDE_CODE_REMOVE: AiAppSnippet = {
  label: "Command to remove an old entry",
  hint: "Only if Claude Code already has personpress: run this first, then the command above.",
  build: () => "claude mcp remove personpress --scope user",
};

// Checked 2026-12-24 against https://docs.grok.com/build/agents-window/mcp. The
// address is right: since the maker renamed Cursor to Grok Build,
// cursor.com/docs/mcp sends readers there. The file kept its old name.
const CURSOR_SETTINGS: AiAppSnippet = {
  label: `Settings for ${CURSOR_NAME}`,
  hint: "The file is .cursor/mcp.json in your home folder. If it already lists servers, add only the personpress part inside mcpServers, with a comma between the servers. If personpress is already there, put this in its place.",
  build: () => JSON.stringify({ mcpServers: { personpress: { url: MCP_SERVER_URL } } }, null, 2),
};

/** For any app without steps of its own: what its settings can ask for. */
export const ANY_APP_SNIPPETS: readonly AiAppSnippet[] = [
  SERVER_URL,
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
    steps: [
      {
        text: "Open claude.ai/customize/connectors in your browser. On a Team or Enterprise plan, an Owner adds it first, in Organization settings under Connectors. You then find it in your list and go straight to Connect.",
      },
      { text: "Select Add, then Add custom connector." },
      { text: `Paste the server URL. If there is a field for a name, type ${BRAND_NAME}. Select Continue.`, snippets: [SERVER_URL] },
      { text: "Keep the options marked Detected and select Add." },
      { text: `Select Connect. ${ALLOW}` },
      { text: "In a chat, select the plus button, then Connectors, and turn on the one you added." },
      checkStep("Claude"),
    ],
  },
  {
    id: "chatgpt",
    label: "ChatGPT",
    method: "sign_in",
    // Checked 2026-12-25. OpenAI's help names Business, Enterprise and Edu. A Pro account connected, read and saved a change that day.
    plan: "needs a Pro, Business, Enterprise or Edu plan",
    needs: "Needs a Pro, Business, Enterprise or Edu plan, on the web. In a workspace, an admin or owner adds it, or lets others add it on Enterprise and Edu.",
    guideUrl: "https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt",
    // The names of the buttons: https://developers.openai.com/plugins/deploy/connect-chatgpt, checked 2026-12-25.
    steps: [
      { text: "Open chatgpt.com in your browser. Select Plugins, then the plus button, then Add custom MCP server." },
      {
        text: `Type ${BRAND_NAME} as the name and paste the description. Under Connection, paste the server URL.`,
        snippets: [CHATGPT_DESCRIPTION, SERVER_URL],
      },
      { text: "Choose OAuth for the authentication. Tick I understand and want to continue, then select Create as a plugin." },
      { text: ALLOW },
      { text: `Install the plugin. Then start a new chat, type @ and choose ${BRAND_NAME}.` },
      checkStep("ChatGPT"),
    ],
  },
  {
    id: "claude-code",
    label: "Claude Code",
    // The shared settings: https://code.claude.com/docs/en/desktop and /vs-code-settings, checked 2026-12-24.
    needs: "You set it up in a terminal, so the claude command has to be installed. The desktop app and the VS Code extension on the same computer then use the same connection.",
    guideUrl: "https://code.claude.com/docs/en/mcp",
    method: "sign_in",
    steps: [
      {
        text: "Run this command in a terminal, not inside Claude Code.",
        snippets: [CLAUDE_CODE_COMMAND, CLAUDE_CODE_REMOVE],
      },
      { text: "Type claude in the terminal and press Enter to start Claude Code. If it was already open, close it first." },
      {
        text: `Type /mcp, choose personpress and follow the steps to sign in. ${ALLOW} If the browser does not open, copy the address that Claude Code shows and open it there.`,
      },
      checkStep("Claude Code"),
    ],
  },
  {
    // It ignores a token header when the server offers sign-in.
    id: "cursor",
    label: CURSOR_NAME,
    needs: "Works in the desktop app, through its MCP settings file.",
    guideUrl: "https://docs.grok.com/build/agents-window/mcp",
    method: "sign_in",
    steps: [
      {
        text: "Open your home folder, then the folder .cursor in it. A Mac hides it: press Command, Shift and the period key in Finder to see it. If the folder is not there, create it.",
      },
      {
        text: "Open the file mcp.json in that folder with a text editor, or create it. Paste this into it and save it.",
        snippets: [CURSOR_SETTINGS],
      },
      { text: `Restart ${CURSOR_NAME}. Then open Customize in the sidebar and check that personpress is turned on.` },
      {
        // Where to look: the same page, checked 2026-12-25. A token is no way out here, see above.
        text: `When it asks you to sign in, do so. ${ALLOW} If it does not ask, open the Output panel with Ctrl, Shift and U, or Command, Shift and U on a Mac. Then select MCP Logs to see why.`,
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
      { text: `Add the server URL. If the app then lets you sign in, you do not need a token. ${ALLOW}`, snippets: [SERVER_URL] },
      {
        text: `If it asks for a header instead, create an access token. Add the header, with your token in place of ${TOKEN_PLACEHOLDER}.`,
        createToken: true,
        snippets: ANY_APP_SNIPPETS.filter((snippet) => snippet !== SERVER_URL),
      },
      checkStep("your app"),
    ],
  },
];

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

/** The apps that can connect today. */
export const READY_APPS: readonly AiApp[] = AI_APPS.filter(appSteps);

/** The app `?app=` names, when it can connect today. */
export function findReadyApp(id: unknown): AiApp | null {
  return READY_APPS.find((app) => app.id === id) ?? null;
}
