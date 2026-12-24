# AI agents: access, setup and consent

Date: 2026-12-24. Author: Sally (UX). Design only. Builds stories 35-4 (sections 1, 2, 5) and 35-5 (sections 3, 4).

Sources: `epics-mcp.md`, `epic-35-context.md`, `spec-35-2-mcp-server-and-access-tokens.md`, the kit (`ux-design-kit-names-statuses-2026-12-03.md`), `EXPERIENCE.md`, `DESIGN.md`, and the components in `frontend/components/ui`. The kit wins where anything here seems to differ. Paths are relative to `frontend/`.

## 0. Direction

**The person.** Sarah runs a small agency. She already talks to Claude every day and wants to say "draft next week for Acme" without opening another tab. She has never heard of MCP. She has two questions: "How do I turn it on?" and "Can it post something I have not seen?" Every screen answers the second before it asks her to act.

**Principles**
1. Start from the app she uses, not from the credential. "Which AI app do you use?" decides whether she sees a sign-in or a token.
2. Say the risk where the choice is made, in plain words, every time.
3. Paper Style stays quiet. The one distinctive element is the **access sheet** (2.2): one sunken strip ruled into what Draft only allows, what Full access adds, and what no agent can do.

**Words**

| Word | Meaning | Never |
|---|---|---|
| AI app | The product the person uses: Claude, ChatGPT, Cursor | "MCP client", "integration" |
| Agent | The AI working inside PersonPress through an AI app | "bot" |
| Access token | A password for one AI app | "API key", "secret" |
| Draft only / Full access | The two levels | "scope", "read/write" |
| Connected app | An AI app that signed in | "connection" (that is a platform) |

"MCP" appears once on the page, in the "Another app" steps, because that app's own settings will use the word. "Draft only" is a level name. A Campaign an agent makes still shows **Needs review**, and hidden articles are still **Hidden**.

### Shared copy and code

Put these in `lib/aiAgents.ts` and use them on both the page and the consent screen, so the wording cannot drift.

| Key | Text |
|---|---|
| `DRAFT_HINT` | Writes and edits work that waits for your review. It cannot publish. |
| `FULL_HINT` | Can also publish to your real accounts without you checking first. |
| `FULL_WARNING_TITLE` | This agent can publish without you checking first |
| `FULL_WARNING` | It can post to your real accounts, schedule posts and change articles that are already live. Choose Full access only for an agent you trust to do that on its own. |
| `NEVER_LINE` | No agent can change your password or billing, connect or disconnect platforms, or delete a Client or your account. |
| `ALL_CLIENTS_LINE` | Access covers every Client in your account. |

**AccessLevelChoice** is one shared component: `ChoiceGroup layout="cards"`, label "What can this agent do?", options "Draft only" (`DRAFT_HINT`) and "Full access" (`FULL_HINT`), Draft only selected. While Full access is selected, an `InlineAlert tone="act" live` with the warning shows directly under the group. Pass `instructions="Use the arrow keys to move, then press Enter or Space to choose."`

**Server URL:** `NEXT_PUBLIC_API_URL` plus `/mcp`, one constant. It must equal the public resource URL in the backend config.

**Dates:** "24 Mar 2027" (`en-GB`, short month, parsed with `asUtcDate`). Last used: "Last used today", "Last used yesterday", then "Last used 12 Dec 2026", or "Not used yet".

---

## 1. "AI agents" on /account

**Purpose:** tell people this exists, show whether anything has access, and link to the page. No controls here.

**Placement:** an `AccountSection` with id `ai-agents`, between Profile and Plan and usage. Add the id to `SECTION_IDS` and `lib/plans/links.ts`.

```
Desktop                                            375 px
AI agents                          (H2)            AI agents
Let Claude, ChatGPT, Cursor or another AI app      Let Claude, ChatGPT, Cursor or
work in PersonPress for you. You decide whether    another AI app work in ...
it can publish.
2 apps and 1 token have access. 1 can publish      2 apps and 1 token have access.
without your review.                               1 can publish without your ...
[ Manage AI agents ]                               [ Manage AI agents ]
```

| State | Status line | Button (secondary) |
|---|---|---|
| Loading | One `Skeleton` line, same height as the text | Manage AI agents |
| Nothing has access | No AI app has access yet. | Set up AI agents |
| Some have access | "{n} apps and {n} tokens have access." Leave out a zero part. Add "{n} can publish without your review." when any is Full access. | Manage AI agents |
| A token expires within 7 days | Add: "{name} expires on 24 Mar 2027." For several: "{n} tokens expire soon." | Manage AI agents |
| Load failed | We could not check which AI apps have access. | Manage AI agents |

Count active access only. Until 35-5 ships, count tokens only. A failed load is graphite text, not an alert, because the page behind the button has the retry.

**Keyboard and screen reader:** H2 takes focus from `/account#ai-agents` like the other sections. The status line is plain text, not a live region. The button is a link (`Button href`).

**Acceptance**
- 1a. With no access, the button reads "Set up AI agents" and goes to `/account/ai-agents`.
- 1b. With one Full access token, the text says 1 can publish without your review.
- 1c. If the request fails, the button still works and the rest of Account is unaffected.
- 1d. `#profile`, `#choose-plan` and `#billing` still scroll and focus correctly.

---

## 2. /account/ai-agents

**Purpose:** connect an AI app in under three minutes, and see and stop everything that has access.

Order: access sheet, Connect an AI app, Connected apps (section 3), Access tokens. No sidebar item; Account stays current.

### 2.1 Layout

```
Desktop (text blocks max-w-prose, lists full width)
+------------------------------------------------------------------+
| < Back to Account                                                |
| AI agents                                                  (H1)  |
| Let an AI app work in PersonPress for you.                       |
|                                                                  |
| What agents can do                                         (H2)  |
| +== access sheet (paper-deep) ================================+ |
| | Draft only                                                   | |
| |   See your Clients, content and results                      | |
| |   ...                                                        | |
| |--------------------------------------------------------------| |
| | Full access also                                             | |
| |--------------------------------------------------------------| |
| | No agent can                                                 | |
| +==============================================================+ |
|                                                                  |
| Connect an AI app                                          (H2)  |
| Which AI app do you use?                                         |
| [Claude] [ChatGPT] [Claude Code] [Cursor] [Another app]          |
| 1. Create an access token ...            [ Create access token ] |
| 2. Copy this ...                                                 |
|    +-- CodeBlock ----------------------------------- [Copy] --+  |
|                                                                  |
| Connected apps                                             (H2)  |
| Access tokens                       (H2)          [ New token ]  |
| +--------------------------------------------------------------+ |
| | Cursor on my laptop   [Full access] [Expires soon]  [Revoke] | |
| | Starts with ppa_k3Jd. Expires 28 Dec 2026. Last used today.  | |
| +--------------------------------------------------------------+ |
| v Past tokens (2)                                                |
+------------------------------------------------------------------+

375 px
+-------------------------------+
| < Back to Account             |
| AI agents                     |
| (access sheet, full width)    |
| Which AI app do you use?      |
| [Claude]      [ChatGPT]       |
| [Claude Code] [Cursor]        |
| [Another app]                 |
| 1. Create an access token ... |
| [ Create access token       ] |
| 2. Copy this ...              |
| | claude mcp add ...        | |
| | [ Copy                  ] | |
| Access tokens                 |
| [ New token                 ] |
| Cursor on my laptop           |
| [Full access] [Expires soon]  |
| Starts with ppa_k3Jd          |
| Expires 28 Dec 2026           |
| Last used today               |
| [ Revoke                    ] |
+-------------------------------+
```

Components: `PageHeader` with `back={{href:"/account", label:"Back to Account"}}`; own `loading.tsx` (`SkeletonGroup label="AI agents"`) and `error.tsx` (`SectionError`). Failed queries inside the page use `InlineAlert tone="danger"` with "Try again", as Account does. Each list loads and fails alone.

### 2.2 Access sheet

`Card tone="sunken" padding="lg"`: three groups split by a 1px ink rule, each an H3 and a `ul`. Same stacked order at every width, so nothing depends on comparing columns.

- **Draft only**
  - See your Clients, content, articles and results
  - Add a Client and update a brand voice
  - Write Campaigns and week plans, and add images and video
  - Edit a Campaign that needs review and is not scheduled
- **Full access also**
  - Approve, schedule and publish to your real accounts without you checking first
  - Change articles, including live ones
- **No agent can**
  - Change your password or billing
  - Connect or disconnect a platform
  - Create access tokens
  - Export your data, or delete a Client or your account

Below the sheet, graphite: "Access covers every Client in your account. What an agent makes counts toward your plan, the same as when you make it."

Only list what works on the day it ships. Clips are added with 35-6.

### 2.3 Connect an AI app

A segmented `ChoiceGroup`, label "Which AI app do you use?", nothing selected at first. The steps show under it as an `ol`. `?app=cursor` preselects, so the public page (35-7) can link to it. Text labels only, no brand logos.

Each app is one entry in `lib/aiApps.ts`: `{ id, label, method: "sign_in" | "token", steps, snippet? }`. The method is data: when an app is confirmed to support sign-in, only its entry changes. Before 35-5, leave out `sign_in` apps and show this under the picker: "Claude and ChatGPT sign in instead of using a token. That is not available yet."

**Sign-in steps (Claude, ChatGPT)**
1. "In {app}, open the settings and add a custom connector." **[verify at build time: menu path, name of the option, plan or role needed]**
2. "Paste this server URL." CodeBlock, label "Server URL".
3. "{app} opens a PersonPress page. Choose what it can do, then select Allow."

Note: "You do not need an access token."

**Token steps (Claude Code, Cursor)**
1. "Create an access token. You will see it once." Button "Create access token" (the page's only primary).
2. Claude Code: "Run this command in your terminal, with your token in place of YOUR_TOKEN." Cursor: "Add this to Cursor's MCP settings file, with your token in place of YOUR_TOKEN." **[verify at build time: command, file location, format]**
3. "Ask {app} to list your PersonPress Clients. If it names them, you are connected."

Starting snippets, all **[verify at build time]**:

```
claude mcp add --transport http personpress {SERVER_URL} --header "Authorization: Bearer YOUR_TOKEN"

{ "mcpServers": { "personpress": { "url": "{SERVER_URL}",
  "headers": { "Authorization": "Bearer YOUR_TOKEN" } } } }
```

**Another app:** "Your app needs to support remote MCP servers. Look for that name in its settings." Then: "If the app offers to sign in, it needs only the server URL. If it asks for a header, create a token and add both lines." CodeBlocks: "Server URL"; "Authorization header" with `Authorization: Bearer YOUR_TOKEN`; the "Create access token" button. Before 35-5, drop the sign-in sentence.

Under every token method: "Put the token only in the app's settings. Do not paste it into a chat."

### 2.4 Create a token

`Dialog` "New access token", opened by either button. From a step, the name is prefilled with the app label.

```
New access token                                   [X]
Name
Cursor______________________________________
Name it after the app that will use it.

What can this agent do?
(*) Draft only    Writes and edits work that waits ...
( ) Full access   Can also publish to your real ...
[! This agent can publish without you checking first]   only for Full access

Stops working after
[30 days] [*90 days*] [1 year] [No expiry]
Expires on 24 Mar 2027.

Access covers every Client in your account.
                          [ Create token ] [ Cancel ]
```

- Name: `Field` plus `Input`, `maxLength` 80, trimmed. Empty: "Enter a name for this token."
- Expiry: segmented `ChoiceGroup`, 90 days selected. With "No expiry" the line reads "Works until you revoke it."
- Submit label "Create token", loading "Creating". The dialog is not dismissible while creating.
- Reopening always resets to Draft only and 90 days.

| Failure | Shown in the dialog (`InlineAlert danger`, entries kept) |
|---|---|
| Email not verified | "Verify your email before you create a token." Action "Resend email", then "Sent. It can take a minute to arrive." |
| Limit reached meanwhile | You already have 20 active tokens. Revoke one, then create a new one. |
| 429 | Too many attempts. Wait a minute and try again. |
| No response from the server | We could not confirm that the token was created. Check the list and revoke any token you did not copy. (Refetch the list.) |
| Other | The token was not created. Try again. |

`proxy.ts` already keeps unverified people out of the app, so the first row is a safety net for a refused request.

### 2.5 See the token once

A `Dialog` replaces the form.

```
Copy your token now
This is the only time you will see it.

Access token
| ppa_...                                   [Copy] |

Command for Claude Code          (only when opened from an app's steps)
| claude mcp add ... Bearer ppa_...         [Copy] |

Put the token only in the app's settings. Do not paste it into a chat.
                                          [ Done ]
```

- The second block has the token filled in. Without a chosen app it is "Authorization header".
- Copying either block counts as copied. Esc, close or Done before that opens a `ConfirmDialog`: "Close without copying the token?", consequence "You will not be able to see this token again.", confirm "Close anyway", cancel "Back to the token", tone danger.
- The raw token lives in component state only and is cleared on close. Never put it in the query cache, storage, a URL, a log or the page behind.

### 2.6 Token list

`ul` of `Card as="li"`. Header button "New token" (secondary). Name wraps and never truncates. The level is a bordered text tag in the style of the `ChoiceGroup` badge, not a status. Revoke is a quiet `Button` named "Revoke {name}" (visible word first).

Statuses: add an `access` domain to `lib/status.ts`. An active token has no badge.

| Status | When | Badge family | Row shows |
|---|---|---|---|
| Expires soon | 7 days or less left | Act | Revoke |
| Expired | Past its date | Closed, plain | "This app can no longer reach PersonPress." Button "Create a replacement" |
| Revoked | Revoked | Closed, plain | "Revoked 12 Dec 2026", no action |

Tokens that expired in the last 30 days stay in the main list, because that is where someone looks when an agent stops. Older expired and all revoked tokens go in `Disclosure` "Past tokens ({n})". "Create a replacement" prefills the name; the level goes back to Draft only.

Line under the heading: "An access token is a password for one AI app. Use a different token for each app. Resetting your password turns off every token."

| State | Treatment |
|---|---|
| Loading | `SkeletonGroup label="Access tokens"`, two rows; "New token" stays enabled |
| Empty | `EmptyState inline`: "No access tokens yet. Some AI apps need one to connect." |
| Error | "We could not load your access tokens." Action "Try again". "New token" stays enabled; the server enforces the limit. |
| Limit reached | "New token" and "Create access token" use `disabledReason`: "You have 20 active tokens, the most allowed. Revoke one first." |
| Created | List refetched; toast on Done: "Token created." |
| Plan blocked | One `InlineAlert info` under the page header. Creating tokens stays allowed. |

Plan-blocked text (the shell banner already carries the reason and the action, so no second button):
- Trial ended or plan canceled: "Agents can read your content, but they cannot create or publish until you choose a plan."
- Payment due: "Agents can read your content, but they cannot create or publish until your payment goes through."

**Revoke:** `ConfirmDialog`, tone danger, "Revoke {name}?", irreversible, confirm "Revoke token", loading "Revoking". Consequences:
- The AI app using this token loses access right away.
- Everything it made stays in PersonPress.
- Full access only: "Posts already scheduled will still go out. To stop one, open its Campaign and select Unschedule."

Success toast: "Token revoked." Failure, in the dialog: "The token was not revoked. It still works. Try again." If the server says it is already gone, treat it as success and refetch.

### 2.7 Keyboard and screen reader

- Tab order follows reading order. Each `ChoiceGroup` is one tab stop: arrows move, Enter or Space chooses.
- Choosing an app does not move focus. A polite status says "Steps for Cursor".
- The form opens with focus on Name. An empty name returns focus there on submit.
- The token dialog opens with focus on its first Copy button. Focus returns to the button that opened the form.
- After a revoke, focus goes to "New token". Revoke dialogs focus Cancel first.
- Full access is written in words in every row; the badge and icon only support it.

**Acceptance**
- 2a. Draft only and 90 days are selected on every open. Submitting unchanged sends `draft` and `expires_in_days: 90`. "No expiry" sends `null`.
- 2b. Choosing Full access shows the warning before submit, and choosing Draft only removes it.
- 2c. After the token dialog closes, the raw token is nowhere in the DOM, query cache or storage.
- 2d. Closing before a copy asks first; closing after a copy does not.
- 2e. At 20 active tokens both create buttons are `aria-disabled`, focusable and explain why. Revoked and expired tokens do not count.
- 2f. A token that expired yesterday is in the main list with "Expired" and "Create a replacement".
- 2g. Revoking a Full access token names scheduled posts; revoking a Draft only token does not.
- 2h. `/account/ai-agents?app=cursor` opens with Cursor's steps.
- 2i. At 375 px nothing scrolls sideways and every target is at least 44px.
- 2j. No "verify at build time" marker or placeholder menu name remains in shipped copy.

---

## 3. Connected apps

**Purpose:** show AI apps that signed in, and stop any of them. Hidden until 35-5 ships.

Line under the heading: "AI apps you allowed by signing in to PersonPress."

```
Desktop
| ChatGPT              [Draft only]                  [Disconnect]  |
| Sends you back to chatgpt.com. Connected 12 Dec 2026.            |
| Last used today.                                                 |
375 px: name, tag, one fact per line, full-width Disconnect
```

Same row as 2.6. The name is what the app calls itself, so the redirect host is always shown (4.2 has the wording for local apps). Two sign-ins from one app are two rows, told apart by date.

| State | Copy and treatment |
|---|---|
| Loading | `SkeletonGroup label="Connected apps"`, one row |
| Empty | `EmptyState inline`: "No connected apps. Choose your AI app above to connect one." |
| Error | "We could not load your connected apps." Action "Try again" |
| Expired sign-in | Badge "Expired" and "Connect again from the app." Button "Remove" (no dialog: it already has no access) |
| Disconnected | Row removed. Toast "{name} disconnected." |

**Disconnect** dialog: "Disconnect {name}?", tone danger, confirm "Disconnect app", loading "Disconnecting". Consequences: "It loses access right away.", "Everything it made stays in PersonPress.", "Your connected platforms do not change.", plus the scheduled-posts line for Full access. No "cannot be undone": the person can connect again. Failure: "{name} was not disconnected. It still has access. Try again."

There is no level editor. Under the list: "To change what an app can do, disconnect it and connect it again."

**Keyboard and screen reader:** as 2.7. The button's name is "Disconnect {name}". After success, focus goes to the "Connected apps" heading (`tabIndex={-1}`).

**Acceptance**
- 3a. Each row shows name, redirect host, level, connected date and last used.
- 3b. After disconnecting, the app's next request is refused with 401.
- 3c. An app named `<b>PersonPress</b>` shows as plain text.
- 3d. One list failing does not hide the other.

---

## 4. Consent page

**Purpose:** a person who came from an AI app decides, with true information, whether to let it in.

Route: `/oauth/consent`, outside `app/(app)`: no sidebar, banner or toasts. A layout like onboarding (top aligned, `px-4`), content 480px wide, `BrandLogo` above. It never renders in a frame. The request is read from the server by the opaque cookie id; nothing shown comes from the page URL.

### 4.1 Wireframe

```
Desktop: 480px column, centred            375 px: same order, 16px sides
        PersonPress                       +-------------------------------+
Let "ChatGPT" use PersonPress?   (H1)     | PersonPress                   |
                                          | Let "ChatGPT" use             |
Sends you back to   chatgpt.com           | PersonPress?                  |
Your account        sarah@acme.com        | Sends you back to             |
                    Use another account   | chatgpt.com                   |
Access              Every Client          | Your account                  |
                                          | sarah@acme.com                |
[i PersonPress has not checked this app]  | Use another account           |
                                          | [i ... not checked ...]       |
What can this agent do?                   | What can this agent do?       |
[* Draft only  Writes and edits ...  ]    | [* Draft only ...           ] |
[  Full access Can also publish ...  ]    | [  Full access ...          ] |
[! warning, Full access only         ]    | No agent can change ...       |
No agent can change your password ...     | [ Allow                     ] |
[ Allow ] [ Cancel ]                      | [ Cancel                    ] |
You can stop this at any time in          | You can stop this ...         |
Account, AI agents.                       +-------------------------------+
```

### 4.2 Copy

- H1: `Let "{name}" use PersonPress?` The quotation marks stay: the name is a claim. If there is no name: "Let an AI app use PersonPress?"
- Identity notice (`InlineAlert info`), title "PersonPress has not checked this app". Body: "Its name is what the app calls itself. Continue only if you just started this yourself and {host} is the address you expect."
- "Sends you back to":
  - Web address: the full host, in body type, wrapping, never shortened. International names in their `xn--` form.
  - `localhost` or `127.0.0.1`: "An app on this computer".
  - App link such as `cursor://`: "An app on this device (cursor)".
  - For the last two the notice ends: "Continue only if you just started this yourself from an app on this device."
- Level: `AccessLevelChoice`. If the app asked for full access, Draft only is still selected, and `FULL_WARNING` still shows when the person changes it.
- Then `NEVER_LINE`, and "You can stop this at any time in Account, AI agents."
- "Allow" (primary, loading "Allowing") and "Cancel" (secondary), equal width on mobile.

`Use another account` logs out, keeps the request and shows the login page.

### 4.3 States

| State | Title | Body | Action |
|---|---|---|---|
| Loading | none | `SkeletonGroup label="the request"` | none |
| Allow failed | page stays | `InlineAlert danger`: "The app was not connected. Try again." | Allow |
| Allowed | You are connected | "Go back to the app to continue. You can close this tab." | Link "Continue to {host}" (local apps: "Open the app") |
| Canceled | Nothing was connected | "You can close this tab." | same link |
| Expired or already used | This request has expired | "Go back to your AI app and connect again. Nothing was connected." | "Go to PersonPress" |
| Invalid | This request is not valid | "PersonPress cannot tell which app sent you here. Go back to your AI app and connect again." | "Go to PersonPress" |
| Signed out | login page | Notice above the form: "Log in to finish connecting your AI app." | Log in, then back to consent |
| Email not verified | Verify your email first | "Open the link we sent to {email}. Then go back to your AI app and connect again." | "Resend email" |
| Onboarding not finished | Finish setting up PersonPress first | "An agent needs a Client to work with. When you finish, go back to your AI app and connect again." | "Continue setup" to `/onboarding` |
| Plan blocked | page stays | The plan-blocked text from 2.6, before the level choice. Allow still works. | none |

"Allowed" and "Canceled" show while the browser leaves, and remain when a local app takes over and the tab stays open. An invalid request never redirects and never shows a link to the app's address. The unverified and onboarding states do not promise to resume, because setup outlasts a short request.

**Needed from 35-5**
- `proxy.ts` must let this route render its own signed-out, unverified and onboarding states; today it redirects all three.
- After login (email or Google), return only to the fixed consent path when the cookie is present. Never take a return address from the URL.
- Allow and Cancel are same-origin POSTs. An app asking again always sees this page again.

### 4.4 Keyboard and screen reader

- Document title: "Connect an AI app | PersonPress". `PageHeader` draws the H1.
- Order: Use another account, level choice, Allow, Cancel. Nothing has autofocus, so a stray Enter cannot allow access.
- The facts are a `dl`. The identity notice comes before the choice in the DOM and is not live.
- When the state changes without a page load, focus moves to the new H1.
- Esc does nothing: this is a page, not a dialog.

**Acceptance**
- 4a. Draft only is selected on load even when the app requests full access; Allow sends `draft` unless the person changed it.
- 4b. The redirect host is visible at 375 px for a 60-character host, unshortened.
- 4c. The name renders as text, limited to 80 characters, with control and text-direction characters removed.
- 4d. Allow after expiry shows "This request has expired" and creates no access.
- 4e. Two quick clicks on Allow send one request.
- 4f. Cancel returns an access-denied answer to the app and creates nothing.
- 4g. A tampered or unknown request shows "This request is not valid" with no outside link or redirect.
- 4h. Signed out, then logged in with email or Google, the person lands on the same request.
- 4i. The response forbids framing.

---

## 5. CodeBlock

**Purpose:** show a value to copy exactly, and copy it in one action. New file `components/ui/CodeBlock.tsx`, exported from `index.ts`.

```ts
interface CodeBlockProps {
  label: string;           // visible, sentence case: "Server URL"
  value: string;           // copied exactly as given
  hint?: string;
  copyName?: string;       // words after "Copy" for screen readers; default: label, lower-case first letter
  onCopied?: () => void;   // button copy, or a manual copy of the whole value
  copyButtonRef?: Ref<HTMLButtonElement>;
  className?: string;
}
```

```
Server URL
+----------------------------------------------------+
| https://api.personpress.com/mcp            [Copy]  |
+----------------------------------------------------+
375 px: value on top, full-width Copy button below
```

- **Look:** `paper-deep` fill, 1px `border`, square, 12px padding. JetBrains Mono 0.875rem in ink. Label in label type, graphite. No syntax colours, title bar or line numbers.
- **Text:** `figure` with `figcaption`, value in `pre > code` with `translate="no"`. It wraps (`whitespace-pre-wrap`, `overflow-wrap: anywhere`), so there is no sideways scroll. The button sits outside `pre`, so selecting text never picks it up.
- **Button:** `Button variant="secondary" size="sm"`, `Copy` icon. Accessible name "Copy server URL": the visible word plus hidden text.

| State | Result |
|---|---|
| Copied | Label "Copied" with `Check` for 2 seconds, same width, focus kept. Polite status: "Copied {copyName}." A second copy announces again. |
| Clipboard refused or missing | The value is selected and this shows under the block, `role="alert"`: "Your browser blocked the copy. The text is selected, so copy it with your keyboard or menu." `onCopied` does not run. |
| Value changed | Goes back to "Copy" |

The component never logs, stores or sends `value`.

**Acceptance**
- 5a. The clipboard receives `value` exactly, including line breaks and quotation marks.
- 5b. `onCopied` runs after a successful button copy, or a manual copy of the full value, and not after a refusal.
- 5c. A 200-character unbroken value fits at 375 px without sideways scroll.
- 5d. With three blocks on a page, each button has a different accessible name.
- 5e. Works by keyboard alone, and under reduced motion.

---

## 6. Build notes

- Guards that apply: `choice-migration` (no hand-drawn radios), `page-header-migration` (no raw H1), `glossary-copy` (retired terms). Use `BRAND_NAME` for the brand.
- Add a copy test for the no-dash and no-exclamation rules over `lib/aiAgents.ts` and the step text. Exclude `snippet`: `--transport` is code.
- Add the `access` statuses to the kit's section 2 and the words in section 0 to its glossary.
- 35-2 should return distinct error codes for "email not verified" and "token limit reached", and keep expired tokens out of the 20.
- 35-5 list items need: id, name, redirect kind and host, level, connected date, last used, expired.
- Check with a keyboard, NVDA or VoiceOver, and axe at 1280 and 375 px.

## 7. Decisions for Boris

| # | Question | Default used here |
|---|---|---|
| Q1 | Should access be limited to chosen Clients? | No for now; the copy says access covers every Client. Agencies are the most likely to ask for this. |
| Q2 | May Full access be combined with "No expiry"? | Yes, with the warning and no extra step. |
| Q3 | Does a password reset also disconnect signed-in apps? | Recommended yes, the same as tokens. If so, add to section 3: "Resetting your password disconnects every app." |
| Q4 | Should revoking Full access offer to cancel what the agent scheduled? | No; the dialog says those posts still go out. |
