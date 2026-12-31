/**
 * Copy of the MCP page and its setup guide. What the levels allow comes from
 * `lib/aiAgents.ts`, the apps from `lib/aiApps.ts` and the tools from
 * `lib/mcpTools.ts`: nothing here repeats them.
 */
import {
  ALL_CLIENTS_LINE,
  ANY_APP_NEEDS,
  APP_READS_LINE,
  CONNECTION_UNUSED_DAYS,
  DEFAULT_TOKEN_LIFETIME,
  DRAFT_HINT,
  DRAFT_LABEL,
  FULL_LABEL,
  FULL_WARNING,
  LOSES_ACCESS,
  MAX_CONNECTED_APPS,
  NEVER_LINE,
  SCHEDULED_POSTS_LINE,
  SIGN_IN_PENDING_LINE,
  SIGN_IN_READY,
  WORK_STAYS_LINE,
  agentsPlanBlockedLine,
} from "@/lib/aiAgents";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { AI_APPS, appLabel, appSteps, joinNames, type AiApp, type AiAppId } from "@/lib/aiApps";
import { BRAND_NAME } from "@/lib/brand";
import { MCP_LIMITS, mcpTool } from "@/lib/mcpTools";
import { TRIAL_DAYS } from "@/components/marketing/plans.data";

const CLAUDE = appLabel("claude");
const CHATGPT = appLabel("chatgpt");
const EDITOR = appLabel("cursor");
/** The apps the H1s and titles below name. */
export const HEADLINE_APPS: readonly AiAppId[] = ["claude", "chatgpt", "cursor"];

/**
 * Stops `next build` when the switch is on and a headline names an app nobody
 * can connect yet. Local development and the tests are not a release.
 */
function checkHeadlineApps() {
  if (process.env.NEXT_PHASE !== "phase-production-build" || !aiAgentsEnabled()) return;
  const missing = AI_APPS.filter((app) => HEADLINE_APPS.includes(app.id) && !appSteps(app)).map((app) => app.label);
  if (missing.length > 0) {
    throw new Error(
      `NEXT_PUBLIC_AI_AGENTS_ENABLED is on, but ${joinNames(missing)} cannot connect yet, and the headlines of /mcp-server name them. Add their steps to lib/aiApps.ts (story 35-5), or build with the switch off.`,
    );
  }
}
checkHeadlineApps();

// Feature + Action + Platform (project naming rule for feature pages).
export const MCP_H1 = `The MCP Server That Writes and Plans Your Content From ${CLAUDE} and ${CHATGPT}`;
export const MCP_TITLE = `MCP Server: Write Posts in ${CLAUDE} and ${CHATGPT} | ${BRAND_NAME}`;
export const MCP_DESCRIPTION = `Ask ${CLAUDE}, ${CHATGPT} or another AI app to write Campaigns and plan your week in your brand voice. Work waits for your review unless you choose Full access.`;

export const MCP_LEDE = `Tell an AI app you use what you need, and the app does the work inside your ${BRAND_NAME} account, in your brand voice. MCP is the standard that connects the app to ${BRAND_NAME}. By default the app writes and you approve.`;

/** Under the first button: what the two apps in the headline take. */
export const APP_PLANS_LINE = AI_APPS.filter((app) => app.plan)
  .map((app) => `${app.label} ${app.plan}.`)
  .join(" ");

/** Where results come from. The tool's own sentence says the same, and a test compares the two. */
export const RESULTS_LINE =
  "Results cover Facebook, Instagram, Threads and LinkedIn company pages, not personal profiles. X and YouTube posts show no numbers.";

/** What Draft only may touch, next to the sentences that say what it writes. */
export const DRAFT_EDIT_LINE = `With ${DRAFT_LABEL}, an agent can change a Campaign only while it needs review and has no scheduled time.`;

/** The one worked example, in order. The stop line falls after the last of `agent`. */
export const ONE_REQUEST = {
  ask: "Write next week's posts for Acme from these notes.",
  tools: ["list_clients", "get_client", "create_week_plan", "get_week_plan"],
  agent: [
    "Finds Acme and reads its brand voice.",
    "Writes the posts, each with a proposed day and time.",
    "Tells you the week is ready and shows you the text.",
  ],
  you: `You read the week in ${BRAND_NAME}, change what you want and approve it. Only then is anything scheduled.`,
};

export interface AgentRequest {
  ask: string;
  result: string;
  /** The tools it takes, by name. The page shows the level the strictest of them needs. */
  tools: readonly string[];
}

export const REQUESTS: readonly AgentRequest[] = [
  {
    ask: "Turn these call notes into a blog article and posts for Acme.",
    result: "You get a Campaign in Acme's brand voice: the article and the posts that go with it. It waits for your review.",
    tools: ["create_campaign"],
  },
  {
    ask: "Plan next week for Acme from this page of notes.",
    result: "You get a week of posts, each with a proposed day and time. Nothing is scheduled until the plan is approved.",
    tools: ["create_week_plan"],
  },
  {
    ask: "Make the LinkedIn post shorter and turn the X post into a thread.",
    result: "It edits the Campaign while that still needs your review and has no scheduled time.",
    tools: ["update_campaign_text", "set_post_format", "set_post_content"],
  },
  {
    ask: "Make an Instagram Reel from the video at this link.",
    result: "It brings in your video, checks that it fits and writes the caption. The link has to open the video file itself.",
    tools: ["import_media_from_link", "plan_media_campaign", "create_media_campaign"],
  },
  {
    ask: "Find the three best moments in Acme's last recording and make clips of them.",
    result: `It reads the recording, picks the moments and sets the titles and captions. You export the clips in ${BRAND_NAME} on your computer. Then it can make a Campaign from each one, and that waits for your review.`,
    tools: [
      "list_recordings",
      "transcribe_recording",
      "suggest_clips",
      "list_clips",
      "edit_clip",
      "set_clip_captions",
      "create_campaign_from_clip",
    ],
  },
  {
    ask: "Which of our posts did best, and what should we write next?",
    result: `It compares your published posts and suggests what to write. ${RESULTS_LINE}`,
    tools: ["get_analytics"],
  },
  {
    ask: "Approve that Campaign. Post on LinkedIn on Tuesday at 9 and on Instagram at 18:00.",
    result: "Each post goes out on your real account at its own time, with no further check.",
    tools: ["approve_campaign", "schedule_campaign"],
  },
  {
    ask: "Write an article for Acme about winter tires and put it live on Friday at 9.",
    result: `The agent writes the article itself and saves it in Blog in ${BRAND_NAME}, where it stays hidden. It goes live on your site at that time, with no further check.`,
    tools: ["get_client", "create_article", "schedule_article"],
  },
];

/** True when one of these tools needs Full access. Throws for a tool the data does not have. */
export function needsFullAccess(tools: readonly string[]): boolean {
  return tools.map((name) => mcpTool(name).level).includes("full");
}

/** What an app asks for before it can connect. */
export function appNeeds(app: AiApp): string {
  return app.needs ?? ANY_APP_NEEDS;
}

/** Where the person removes access, for the kinds of access that exist. */
export const REMOVE_ACCESS_LINE = SIGN_IN_READY
  ? "Open Account, then AI agents. Disconnect the app, or revoke its access token."
  : "Open Account, then AI agents. Revoke the access token the app uses.";

/** What happens then. True for a token and for a sign-in. */
export const STOP_LINES = [`The app ${LOSES_ACCESS}`, WORK_STAYS_LINE, SCHEDULED_POSTS_LINE];

/** How long access lasts, for the kinds of access that exist. */
export const LIFETIME_LINE = [
  `An access token lasts ${DEFAULT_TOKEN_LIFETIME} days unless you choose another time.`,
  SIGN_IN_READY &&
    `An app that signs in stays connected until you disconnect it, reset your password or do not use it for ${CONNECTION_UNUSED_DAYS} days. It is also disconnected when one of its keys is used a second time, because someone may have copied it.`,
]
  .filter(Boolean)
  .join(" ");

/** How many can have access at once, for the kinds of access that exist. */
export const ACCESS_LIMIT_LINE = SIGN_IN_READY
  ? `You can have ${MCP_LIMITS.activeTokens} active access tokens and ${MAX_CONNECTED_APPS} connected apps.`
  : `You can have ${MCP_LIMITS.activeTokens} active access tokens.`;

const NAMED = AI_APPS.filter((app) => app.id !== "other");
const CAN_CONNECT = NAMED.filter((app) => appSteps(app));

export interface McpFaqItem {
  question: string;
  answer: string;
}

/** Rendered in the accordion and in the FAQPage JSON-LD. Each answer opens with the direct answer. */
export const MCP_FAQ: readonly McpFaqItem[] = [
  {
    question: "What is an MCP server?",
    answer: `An MCP server lets an AI app use another product for you. MCP stands for Model Context Protocol, a standard that many AI apps support. Once your app is connected to the ${BRAND_NAME} MCP server, you ask in plain words and it does the work in your account.`,
  },
  {
    question: "Can an AI agent publish without asking me?",
    answer: `Not with ${DRAFT_LABEL}, the level that is selected unless you change it. ${DRAFT_HINT} ${DRAFT_EDIT_LINE} With ${FULL_LABEL} it can. ${FULL_WARNING}`,
  },
  {
    question: "Which AI apps can I use?",
    answer: [
      `You can connect ${joinNames(CAN_CONNECT.map((app) => app.label))}, or another app.`,
      SIGN_IN_PENDING_LINE,
      ...CAN_CONNECT.filter((app) => app.needs).map((app) => `${app.label}: ${app.needs}`),
      `Another app: ${ANY_APP_NEEDS}`,
    ]
      .filter(Boolean)
      .join(" "),
  },
  {
    question: "Do I need to know how to code?",
    answer:
      "No. The setup guide gives you what to copy and says where it goes. After that you ask for things in plain words.",
  },
  {
    question: "Does it cost extra?",
    answer: `No. Connecting an AI app is part of every ${BRAND_NAME} plan and of the ${TRIAL_DAYS}-day free trial. What an agent makes counts toward your plan, the same as when you make it. Your AI app is a separate product with its own plan.`,
  },
  {
    question: "What can an agent never do?",
    answer: `${NEVER_LINE} ${APP_READS_LINE}`,
  },
  {
    question: "Can an agent change or delete my work?",
    answer: `It can change some of it. With ${DRAFT_LABEL} it can edit or reject a Campaign that needs review and is not scheduled, delete images and video from it for good, and replace a brand voice. With ${FULL_LABEL} it can also change what is approved, cancel a schedule, change a live article or its address, and hide the article. ${BRAND_NAME} keeps earlier versions of an article's text only, and each change an agent makes to that text is a version of its own. A brand voice or Campaign text that was replaced cannot be brought back. No agent can delete a Client, an article or your account.`,
  },
  {
    question: "What does the AI app see?",
    answer: `It can read your Clients, their brand voices, your Campaigns, your articles, what is said in your recordings, your results, the names of your connected accounts and your plan. It does not get the video or the sound of a recording, but it can open a clip you exported once that clip is in a Campaign. ${ALL_CLIENTS_LINE} What it reads goes to the company that makes the app, under that company's terms. It does not get your password or the logins of your connected platforms.`,
  },
  {
    question: "How do I stop an agent?",
    answer: `${REMOVE_ACCESS_LINE} ${STOP_LINES.join(" ")}`,
  },
];

// The setup guide (`/mcp-server/docs`).
/** The day the guide's content last changed. Set it by hand with every change to the guide, its data or the app steps. */
export const GUIDE_MODIFIED = "2026-12-29";

export const GUIDE_H1 = `Set Up the ${BRAND_NAME} MCP Server in ${CLAUDE}, ${CHATGPT} and ${EDITOR}`;
export const GUIDE_TITLE = `MCP Server Setup: Connect ${CLAUDE} and ${CHATGPT} | ${BRAND_NAME}`;
export const GUIDE_DESCRIPTION = `Connect ${CLAUDE}, ${CHATGPT}, ${appLabel("claude-code")} or ${EDITOR} to ${BRAND_NAME}. Steps for each app, what an agent can do, the limits and how to stop it.`;

/** First requests, from reading only to writing. */
export const TRY_IT: ReadonlyArray<{ ask: string; then: string; tools: readonly string[] }> = [
  {
    ask: `List my ${BRAND_NAME} Clients.`,
    then: "It names your Clients. If it does, you are connected.",
    tools: ["list_clients"],
  },
  {
    ask: "What needs my review for Acme?",
    then: "It lists the Campaigns that wait for you. Use the name of one of your own Clients.",
    tools: ["get_client", "list_campaigns"],
  },
  {
    ask: "Write a Campaign for Acme about why we answer every call ourselves.",
    then: `It writes a blog article and posts in the brand voice. Open the Campaign in ${BRAND_NAME} to read, change and approve it.`,
    tools: ["create_campaign"],
  },
];

// Every request on the pages promises these tools. A missing one stops the build.
[ONE_REQUEST, ...REQUESTS, ...TRY_IT].forEach(({ tools }) => needsFullAccess(tools));

/** What the person sees, and what to do about it. */
export const PROBLEMS: ReadonlyArray<{ see: string; fix: string }> = [
  {
    see: "The app says it is not authorized, or asks you to connect again.",
    fix: "Its access has expired or was removed, or you reset your password, which ends all access. Connect the app again with the steps above.",
  },
  {
    see: `${BRAND_NAME} says "This request has expired".`,
    fix: "A sign-in works once, for ten minutes. Go back to your AI app and connect again.",
  },
  {
    see: `The agent says it needs ${FULL_LABEL}.`,
    fix: `It has ${DRAFT_LABEL}. Do that step yourself in ${BRAND_NAME}, or remove the access and connect the app again with ${FULL_LABEL}.`,
  },
  {
    see: "The agent says a platform is not connected.",
    fix: `Open the Client in ${BRAND_NAME} and connect the platform there. No agent can do that for you.`,
  },
  {
    see: `The agent says ${BRAND_NAME} could not open your link.`,
    fix: "The link opens a page instead of the file, or it asks for a sign-in. Open it in a private browser window: the image or video itself should show or download.",
  },
  {
    see: "The agent says a clip is not exported, or that its video is out of date.",
    fix: "Open the address it gives you in Chrome or Edge, on the computer that has the recording file, and export the clip there. Then tell the agent to go on. A clip has to be exported again when its times, captions, pauses or framing change.",
  },
  {
    see: "The agent says you have reached a limit of your plan.",
    fix: "What agents make counts toward the same plan as your own work. Monthly limits come back with your next billing period. The number of Clients and the limits of the free trial do not, so change your plan if you need more.",
  },
  {
    see: "The agent says your free trial has ended or your plan is canceled.",
    fix: agentsPlanBlockedLine("trial_expired")!,
  },
  {
    see: "The agent says a payment is due.",
    fix: agentsPlanBlockedLine("past_due")!,
  },
  {
    see: "The agent stops in the middle, or says it took too long.",
    fix: `Look in ${BRAND_NAME} before you ask again. The work can still finish on its own, and asking twice can make it twice.`,
  },
  {
    see: `The app does not use ${BRAND_NAME} at all.`,
    fix: `Say its name in your request: "Use ${BRAND_NAME} to list my Clients." If that does not help, check in the app that personpress is connected and turned on. In ${appLabel("claude-code")}, type /mcp to see it.`,
  },
];
