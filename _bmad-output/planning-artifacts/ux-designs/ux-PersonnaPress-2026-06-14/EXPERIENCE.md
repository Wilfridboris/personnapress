---
name: PersonnaPress
status: final
created: 2026-06-14
updated: 2026-12-03
sources:
  - _bmad-output/planning-artifacts/prds/prd-PersonnaPress-2026-06-14/prd.md
  - design.prd.md
  - _bmad-output/planning-artifacts/architecture.md
  - _bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md
  - _bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md
---

# PersonnaPress — Experience Spine

## Changelog

- 2026-12-03: Added Glossary, Status Set, Navigation, Create Choices, Media Tray and Destination Card sections. Revised Information Architecture, Voice and Tone, Component Patterns, State Patterns, Accessibility Floor and Responsive to match. "Approval Gate" is now "Campaign page", "Brain Dump" is now "notes", status labels are sentence case. Full component specs (props, states, replaced files) live in `ux-design-kit-names-statuses-2026-12-03.md`; product decisions D1 to D11 listed there are pending approval and this spine uses their recommended defaults.
- 2026-06-14: First version.

## Foundation

Desktop-first responsive web on Next.js App Router. Tailwind CSS with a small shared kit in `frontend/components/ui` (Button, StatusBadge, EmptyState, Dialog, ConfirmDialog, PageHeader, Card, Field, InlineAlert, Toast, ChoiceGroup, NumberStepper, Tooltip, Disclosure, SaveStatus, MediaThumb). Pages move onto the kit as they are touched; no page defines its own badge, dialog or primary button. `DESIGN.md` is the visual identity reference; this spine owns behavior, states, and interactions only. Desktop breakpoint is 1024px+; tablet 768–1023px; mobile <768px.

Single-user, multi-client workspace. Each user manages one or more Clients (brand identities); all content is generated and published within the context of one active Client at a time. No team collaboration in v1.

Form-factor note: the product is a desktop tool first. Mobile is supported for light use (reviewing Campaigns, approving scheduled posts) but writing notes and the Campaign page are designed for a keyboard + screen experience. Mobile users who approve are served; mobile users who write are accommodated, not optimized for.

People arrive with different things: notes, a video, a set of images, a long recording, a week to plan. The app is organised around those starting points (see Create Choices), not around how features were built.

## Glossary

One name per concept. Code names (`roadmap`, `brain_dump`, `campaign_posts`, "leg") never appear in the interface. The retired names and the files that still show them are listed in the kit document, section 1.

| Concept | Name in the interface | Meaning |
|---|---|---|
| Client | Client | A brand you publish for. Everything you make belongs to one Client. |
| Brand voice | Brand voice | How a Client writes. The action that rebuilds it is "Update brand voice". |
| Connection | Connection (area: Connections) | A linked account PersonnaPress can post to. |
| Platform | X, LinkedIn, Instagram, Facebook, Threads, WordPress, Webflow, GitHub Pages, Blog | Where a post or article goes. |
| Notes | Notes | What you start a Campaign with. Replaces "Brain Dump". |
| Campaign | Campaign | One piece of work from one starting point (notes, media, a clip, a week plan). Holds an optional article and one post per platform. |
| Campaign page | Campaign page | Where a Campaign is reviewed, edited, approved and published. Replaces "Approval Gate". |
| Post | Post | What goes to one platform in one format. |
| Format | Post, Poll, Thread, Carousel, Multi-image, Story, Document, Reel, Video | The shape of a post. The plain single post is "Post", not "Feed". |
| Post text | Post text | The words of a post. Not "caption" or "description". |
| Captions | Captions | Words burned into a video clip. Only this meaning. |
| Alt text | Alt text | The description of an image for people who cannot see it. |
| Media | Media (on the Campaign page: Media tray) | Images and videos attached to a Campaign. |
| Featured image | Featured image | The Campaign's lead image: the article header and the default image for single-image posts. |
| Article | Article | A long-form piece in the Blog. In a Campaign, the blog part. Status is Published or Hidden, never "draft". |
| Blog | Blog | The area that holds articles. Replaces "My Blog", "Article Manager", "Headless Blog". |
| Plan My Week | Plan My Week | The feature that makes a week of posts from one brief. |
| Week plan | Week plan | One output of Plan My Week. Replaces "Roadmap". |
| Recording | Recording | A long video opened in Clips. |
| Clip | Clip (area: Clips) | A short piece of a recording. Review actions are "Keep" and "Discard". |
| Content | Content | The list of every Campaign for the active Client. |
| Subscription plan | Plan (Account section: Plan and usage) | Starter, Growth or Agency. Every upgrade button says "See plans" and goes to `/account#choose-plan`. |

Labels, buttons, tabs, badges and headings are sentence case. No em-dash, no double-dash and no exclamation marks in interface copy.

## Information Architecture

| Surface | Path | Reached from | Purpose |
|---|---|---|---|
| Dashboard | `/dashboard` | Login / sidebar "Dashboard" | Summary for the active Client: Needs review, Going out next, Recent results |
| Create | dialog | Sidebar "Create"; mobile top bar; empty Dashboard and Content | Four starting points (see Create Choices) |
| Notes | `/campaigns/new` | Create "Write from my notes"; Blog "New article" | Notes input that creates a Campaign and starts writing |
| Post my media | `/campaigns/new/media` | Create "Post my media" | Upload media, choose where it goes, then review |
| Content | `/campaigns` | Sidebar "Content" | Every Campaign for the active Client, with filters |
| Campaign page | `/campaigns/[id]` | Content row, Dashboard, Calendar | Review, edit, approve, schedule, publish a Campaign |
| Calendar | `/calendar` | Sidebar "Calendar" | Month view of scheduled and published posts |
| Clips | `/clients/[id]/clips` | Sidebar "Clips"; Create "Make clips from a recording" | Recordings and their clips for the active Client |
| Recording | `/clients/[id]/clips/[recordingId]` | Clips list | Transcribe, find, edit and export clips |
| Blog | `/articles` | Sidebar "Blog" | Articles, Published or Hidden; "New article" |
| Article | `/articles/[id]` | Blog row | Edit an article, its search description and revisions |
| Plan My Week | `/roadmap` | Sidebar "Plan My Week"; Create "Plan my week" | Week plans for the active Client |
| Week plan review | `/roadmap/[id]/review` | Plan My Week list | Review and approve a week plan |
| Analytics | `/analytics` | Sidebar "Analytics" | Results of published posts |
| Client | `/clients/[id]` | Sidebar "Client" | Tabs: Profile, Brand voice, Connections |
| Brand voice | `/clients/[id]/voice` | Client "Brand voice" tab; onboarding step 2 | Review or edit the brand voice, or run the questionnaire |
| Connections | `/clients/[id]/connections` | Client "Connections" tab | Connect and disconnect platforms |
| All clients | `/clients` | Client switcher "All clients" | List, create and delete Clients |
| Account | `/account` | Sidebar "Account" | Profile, Plan and usage, Billing (`#profile`, `#choose-plan`, `#billing`) |
| Help | `/account/support` | Sidebar "Help" | Support |
| Onboarding | `/onboarding` | First login redirect | Create Client, Brand voice, Connect, First notes |

Sidebar is the persistent navigation shell (see Navigation). Client switcher occupies the sidebar header. Active Client context persists across every surface except All clients and Account.

Modal stacks one level maximum. No dialogs opened on top of dialogs. Confirmation dialogs (destructive actions) are the only exception pattern — they overlay the surface that triggered them.

→ Spine wins on conflict with any mockup or imported asset.

## Navigation

```
[Client switcher: Acme  v]
[ + Create ]
Dashboard
Content
Calendar
Clips
Blog
Plan My Week
Analytics
-------------
Acme            (group label: active Client name)
Client          (tabs: Profile, Brand voice, Connections)

Help
Account
```

| Item | Icon (lucide-react) | Route |
|---|---|---|
| Create | `Plus` | Opens the Create dialog. Primary button, full width. |
| Dashboard | `LayoutDashboard` | `/dashboard` |
| Content | `Files` | `/campaigns` |
| Calendar | `CalendarDays` | `/calendar` |
| Clips | `Scissors` | `/clients/[id]/clips` |
| Blog | `BookOpen` | `/articles` |
| Plan My Week | `CalendarRange` | `/roadmap` |
| Analytics | `BarChart3` | `/analytics` |
| Client | `Building2` | `/clients/[id]` |
| Help | `CircleHelp` | `/account/support` |
| Account | `UserRound` | `/account` |

- One source (`nav-items.ts`) feeds the desktop sidebar, the collapsed sidebar and the mobile drawer.
- Active item: Highlighter fill, 2px Ink left border, `aria-current="page"`.
- The client switcher menu ends with "All clients" and "New client".
- There is no Settings page. Legal pages point to `/account#profile` for export and deletion.
- Pages below the top level have a back link in the page header ("Back to Content", "Back to Blog", "Back to Clips", "Back to Plan My Week", "Back to Client"). No breadcrumbs.

## Voice and Tone

Microcopy. Brand voice and aesthetic posture live in `DESIGN.md § Brand & Style`.

The product speaks with calm authority. It treats the user as a competent professional managing a real workflow. No hedging, no cheerleading, no apologies for being a software product.

| Situation | Do | Don't |
|---|---|---|
| Writing complete | "Your Campaign is ready for review." | "Your draft is ready! 🎉" |
| Writing in progress | "Writing your article..." | "Hang tight! Magic is happening..." |
| Approval prompt | "Review and approve before publishing." | "Take a look at what we made!" |
| Error state | "WordPress returned 401. Check your Application Password." | "Something went wrong. Please try again." |
| Empty Content list | "No Campaigns yet. Start from notes, media, a recording or a week plan." | "You haven't created any content yet! Click below to get started!" |
| Empty Calendar | "Nothing scheduled this month. Approve and schedule a Campaign to see it here." | "Your calendar is empty — let's change that!" |
| Trial expiry banner | "Your trial has ended. Your work is still here; subscribe to create more." | "Oops! Looks like your trial ran out!" |
| Destructive confirm | "Delete Acme? This removes 12 Campaigns, the brand voice and 3 connections. This cannot be undone." | "Are you sure?" |
| Publish success | "Published to WordPress, X and LinkedIn." | "Boom! Your content is live! 🚀" |
| Voice score warning | "Voice match 6/10. Review the tone before approving." | "Hmm, this might not sound quite like you." |
| Not ready to publish | "Not ready: choose a video for this Reel." | "Requires a featured image" (when it does not) |
| Disabled control | "Format is locked while the video is processing." | A greyed-out control with no reason |

Error messages name the platform, the HTTP status code (when applicable), and the resolution path. A disabled control always has a one-line reason next to it, in text. System-generated, AI-generated, and user-edited content each have distinct visual treatments (monospace for generation output, WYSIWYG for edited content) to preserve clarity about provenance.

Toast and button wording match: "Approve" produces "Approved.", "Publish now" produces "Published.", "Hide" produces "Article hidden.".

## Status Set

One `StatusBadge` component and one mapping per object (`lib/status.ts`). The label is always shown in text; colour and icon only reinforce it. Full mapping from backend values is in the kit document, section 2.

| Family | Meaning | Treatment |
|---|---|---|
| Act | You need to do something | Highlighter fill, 1px solid Ink border |
| Moving | The system is working | Paper fill, 1px dashed Ink border, spinning `Loader2` (still under reduced motion) |
| Waiting | Settled, nothing to do yet | White fill, 1px solid Ink border |
| Done | Finished well | Success fill, white text |
| Problem | Failed; needs a fix | Danger fill, white text |
| Closed | Will not happen | Transparent, Border outline, Graphite text, line-through |

Solid border means settled; dashed border means in motion. The same rule applies to media thumbnails and destination cards.

| Object | Statuses (in lifecycle order) |
|---|---|
| Campaign | Writing (Moving), Needs review (Act), Approved (Waiting), Scheduled (Waiting, with time), Publishing (Moving), Published (Done), Partly published (Danger outline, `TriangleAlert`), Failed (Problem), Rejected (Closed) |
| Post | Not included, Writing, Processing video, then the Campaign's label while pending, Publishing, Published (with "View live"), Failed |
| Week plan | Writing, Needs review, Approved, Failed. An approved week plan shows a count line: "12 posts scheduled, 3 published". |
| Clip | To review (Act), Kept (Waiting), Discarded (Closed); export: Exporting, Exported, Export failed |
| Recording | Uploading, Ready to transcribe, Transcribing, Transcribed, Failed, Audio expired |
| Article | Published (Done), Hidden (Waiting). Never "draft". |
| Connection | Connected (Done), Reconnect needed (Act), Missing permission (Act), Not connected |
| Subscription | Trial, N days left; Active; Payment due; Canceled; Trial ended |

"Scheduled" means only that a timed publish exists. The reason for Failed is never in the badge; it is a line under the title ("Publishing failed on LinkedIn: reconnect LinkedIn and retry.").

## Component Patterns

Behavioral. Visual specs live in `DESIGN.md § Components`; props and states of shared components live in the kit document, section 4.

| Component | Use | Behavioral rules |
|---|---|---|
| Content row | Content list, Dashboard | Thumbnail, title, source ("From notes", "From media", "From a clip", "Plan My Week"), one chip per post (platform, format, status), scheduled or published time, "View live" links. The title link covers the row; hover and keyboard focus apply the hard shadow. Status badge updates optimistically on approve/reject. |
| Notes field | Notes page | Auto-expands vertically. Hint under the field: "At least 20 characters." Counter: "N / 10,000 characters." Submit disabled below minimum, with the hint as its reason. No submit on Enter — use the Submit button (prevents accidental generation). |
| Typewriter writing display | Notes → Campaign page transition | Fills the full page content area while writing. Character-by-character reveal in JetBrains Mono. Status line cycles only through the parts being written: "Reading your brand voice..." → "Writing your article..." → "Writing the LinkedIn post..." → "Checking voice match..." → "Making the featured image..." → "Done." |
| Blog WYSIWYG editor | Campaign page "Article" tab; Article page | Rendered HTML editable via contenteditable or lightweight rich-text editor. Toolbar: Bold, Italic, Link, H2, H3, Blockquote, Undo. No raw HTML toggle in v1. Autosaves (see Save status). |
| Media tray | Campaign page | See Media Tray. Replaces the featured image panel, the image pool and the video pool. |
| Destination card | Campaign page | See Destination Card. Replaces the per-platform social post editors. |
| Publish bar | Campaign page footer (sticky) | One chip per included post (thumbnail, platform and format, state). A chip that is not ready is disabled and shows its reason on focus or tap. "Approve" while Needs review; "Publish now" and "Schedule" once Approved. Publish now is disabled while any included post is not ready ("2 posts are not ready"), unless those chips are unticked. After publishing the page stays and the chips show Publishing, then Published with "View live". |
| Save status | Campaign page, Article page header | Autosave 800 ms after typing stops and on blur. Shows "Saving", "Saved", or "Not saved. Retry". Replaces every Save button except Approve. |
| Voice score badge | Campaign page header | Shown only when voice fidelity score fails threshold. Danger-colored text: "Voice match 6/10. Review the tone." Clicking expands inline detail: per-dimension breakdown (tone, cadence, jargon). Does not block Approve. |
| Approve / Reject actions | Publish bar | "Approve" primary button. "Reject" secondary button. Clicking Reject opens a confirmation dialog with optional reason textarea. Both disabled while a publish or writing job is in flight, with the reason shown. |
| Schedule picker | Publish bar | Appears after approval. Datetime picker. Shows resolved timezone next to the input: "Schedules in America/New_York." Confirm sets the scheduled time; Cancel discards without changing status. |
| Client switcher | Sidebar header | Menu showing all Client names, arrow keys move through it. Active client has a check mark. Ends with "All clients" and "New client". Switching client navigates to Dashboard with the new active context. |
| Connection card | Client "Connections" tab | Platform icon, account name and where it posts ("LinkedIn, FastiAds page"). Status badge: Connected, Reconnect needed, Missing permission or Not connected. One primary action ("Connect", "Reconnect") and one quiet "Disconnect", which opens a confirmation dialog. Instagram, Facebook and Threads are three cards that share one sign-in. |
| Webflow Collection selector | Connections / connection setup | Appears after successful Webflow OAuth. Dropdown populated from Webflow CMS API collections list. If the API call fails, falls back to a text input with a documentation link. [ASSUMPTION] |
| Voice questionnaire | Brand voice (fallback) | Three-step wizard. Step 1: three tone slider pairs (Formal↔Casual, Professional↔Friendly, Concise↔Elaborate), each 1–5. Step 2: up to 3 sample text paste areas labeled "Paste a piece of writing that sounds like you." Step 3 (optional): up to 3 URL fields labeled "A writer whose style you admire." Submit triggers extraction. [ASSUMPTION] |
| Content Calendar | Calendar surface | Month view, read-only. Shows posts at their real publish or scheduled time with platform icon and format. Posts waiting for review show faintly with a "Needs review" badge. Platform filter. Clicking an entry opens its Campaign page. No drag-to-reschedule in v1. [ASSUMPTION per PRD A-24] |
| Upgrade banner | Global (trial ended, payment due, canceled) | Full-width bar inside the shell, above the page header. Non-dismissible. "See plans" button goes to `/account#choose-plan`. Disappears on subscription activation. Pushes layout down, does not overlay. |
| Retry panel | Campaign page (Failed or Partly published) | Lists each platform with its error message and a per-platform "Retry" button. Shows attempt count: "Attempt 1 of 3." |
| Status badge | Everywhere a status appears | See Status Set. No page defines its own badge. |
| Empty state | Every list | Title, one sentence saying what to do next, one primary action. Copy in the kit document, section 4.3. |
| Confirm dialog | Destructive actions | Lists exactly what is removed; says "This cannot be undone." when true; confirm button is verb plus object ("Delete Acme"); focus starts on Cancel. Never a native `window.confirm`. |

## Create Choices

The sidebar "Create" button opens a dialog titled "Create", subtitled with the active Client ("For Acme"). The same four cards show inline on the empty Dashboard and the empty Content page.

| Choice | Description shown | Goes to |
|---|---|---|
| Write from my notes (`PenLine`) | "Paste notes or talk them through. PersonnaPress writes the article and posts in Acme's voice." | Notes page, with "Article and posts" / "Posts only" at the top |
| Post my media (`ImagePlay`) | "Start from a video or images. Pick where it goes, then review the text." | Post my media |
| Make clips from a recording (`Scissors`) | "Open a long video, find the best moments and post them as clips." | Clips, with "Open a recording" focused |
| Plan my week (`CalendarRange`) | "A week of posts from one brief, scheduled across your platforms." | Plan My Week brief |

Each choice is a card link (title, description, icon). No numbering: they are alternatives, not steps. Blog "New article" opens the Notes page with "Article and posts" preselected.

Post my media is three steps:
1. **Add media.** Drop zone and "Choose files". Images and videos; each file shows its own progress.
2. **Choose where it goes.** One row per connected platform. Platforms the media fits are ticked with the chosen format ("Instagram, Reel"). Platforms it does not fit are unticked with the reason ("Threads: this video is 6:10; Threads takes up to 5:00."), or offered as "Text only". The format can be changed per row. Unconnected platforms: one line, "Connect Facebook or Threads to post there." Optional short field: "Anything to say about it?". Button: "Write posts".
3. **Review.** The Campaign page opens with every destination card already set to its format and media, and post text being written.

States: no Client yet ("Create a Client first. Everything you make belongs to one." with "New client"); trial ended (all choices disabled, banner with "See plans"); allowance used (the affected choices disabled with the reason under each: "You have used 10 of 10 Campaigns this month. Resets on 1 Jan."). Disabled cards stay focusable so the reason is heard.

## Media Tray

The top band of the Campaign page, under the header. One place for every image and video in the Campaign.

- **Surface:** sunken strip (Paper deep `#F0F0ED`), 1px Border top and bottom. Header row: "Media", item count, "Add media", "Generate image" with remaining count ("2 of 3 left").
- **Items:** a wrapping grid of 96px square thumbnails with a 1px Ink border. Videos show a play icon and duration. The featured image carries a Highlighter tab reading "Featured". Under each item: "Used in: Instagram Reel, LinkedIn" or "Not used yet". After two rows: "Show all 14". No horizontal scrolling strip.
- **Item menu:** "Make featured image" (images), "Edit alt text", "Replace", "Remove". Replace is an upload and is never blocked by the AI image allowance. Removing an item that a post uses asks first and names the posts affected.
- **Item states:** Uploading (progress and percent), Processing video (dashed border), Ready, Failed ("Upload failed." with Retry), Expiring ("Expires in 2 days"), Expired ("Expired. Upload again.").
- **Empty:** "No media yet. Add images or a video, or generate an image." The band stays visible.
- **Published Campaign:** read-only except alt text on media not yet published.
- Files can be dropped onto the tray; "Add media" is the keyboard and touch path. Order is set per post, not in the tray.

## Destination Card

One card per connected platform, always present, in this order inside:

1. **Header:** platform icon, platform name, account line ("acme.studio"), the post's status badge, overflow menu with "Remove from Campaign".
2. **Format:** segmented choice of the formats the platform can publish today, with a one-line hint for the selected one ("A vertical video, shown in Reels and the feed. Up to 15 minutes."). Hints come from the backend limits, never typed into the frontend. Locked with a written reason while a video is processing or the post is publishing.
3. **Media:** the items chosen from the tray, in order. "Choose from media" opens a picker where items that do not fit are disabled with a reason. Carousel and multi-image order uses "Move earlier" / "Move later" buttons.
4. **Post text:** labelled field with the platform's character counter; autosaves. Thread: one field per part. Poll: question and choices.
5. **Ready line:** at the card's foot. "Ready: Reel with a 0:24 video." or "Not ready: choose a video for this Reel." Several gaps are listed in one sentence. The publish bar and Publish now use the same sentence; there is one readiness source.

| Card state | Treatment |
|---|---|
| Not included | Header only, "Not included" badge, "Not in this Campaign." and "Add Instagram". |
| Writing | Dashed border; typewriter line "Writing the Instagram post". |
| Needs review / Approved / Scheduled | Editable. |
| Publishing | Read-only, dashed border, ready line "Publishing to Instagram". |
| Published | Read-only, "Published Thu 18 Jun, 9:02 AM." with "View live". |
| Failed | Danger border; the platform's message and fix, and "Retry Instagram". |

Editing stays available after approval (no Edit toggle). The first change returns the Campaign to Needs review with a note: "You changed the LinkedIn post, so this Campaign needs review again. It stays scheduled for Thu 18 Jun, 9:00 AM, but will not go out until you approve it."

Platforms the Client has not connected get no card; one line under the cards reads "Connect Facebook or Threads to post there."

## State Patterns

| State | Surface | Treatment |
|---|---|---|
| Initial page load | All | Skeleton placeholders match layout: sidebar links, content rows, form fields. No spinner — layout holds shape while data loads. Each main section has a `loading.tsx`. |
| Page failed to load | All | Section `error.tsx`: "This page did not load." with "Try again" and "Go to Dashboard". |
| Empty Content list | Content, Dashboard | Center of content pane. H2 "No Campaigns yet." Body: "Start from notes, media, a recording or a week plan." The four Create cards below. |
| Writing | Notes → Campaign page | Typewriter animation fills content area. Navigation away is blocked with a confirm dialog: "Writing is in progress. Leaving does not stop it; the Campaign will be on the Dashboard when it is ready." |
| Writing failed | Content row, Campaign page | Status badge shows Failed. Line under the title: "Writing failed." with "Retry from your notes". |
| Campaign page: Needs review | Campaign page | Media tray, article tab (if any) and destination cards visible. Publish bar with Approve / Reject always visible (sticky). |
| Campaign page: Approved, not yet published | Campaign page | Publish bar shows "Publish now" and "Schedule". Cards stay editable (see Destination Card). |
| Campaign page: Scheduled | Campaign page | Header shows "Scheduled, Thu 18 Jun, 9:00 AM" with "Change time" and "Unschedule". |
| Campaign page: Published | Campaign page | Publish bar replaced by a summary: date, time, and "View live" per platform. Cards read-only. Content still visible for reference. |
| Campaign page: Rejected | Campaign page | "Rejected" status shown. "Write again from the same notes" primary CTA. Optional: edit the notes before writing again. |
| Campaign page: Failed or Partly published | Campaign page | Retry panel shown (see Component Patterns); failed cards show their own error and Retry. |
| Brand voice: reading | Client / Onboarding | Progress indicator: "Reading [url]..." then "Building the brand voice..." in monospace label type. |
| Brand voice: ready | Brand voice tab | Fields pre-populated. User reviews; each field is editable. "Confirm brand voice" primary CTA. The tab shows a preview sentence in the voice and "Edit". |
| Brand voice: failed (no readable content) | Brand voice tab | Error message: "Could not read content from [url]. Answer the voice questionnaire to set up the brand voice." Primary CTA opens the questionnaire. |
| Connection: OAuth pending | Connections | Popup open indicator. Card shows "Connecting...". Completion updates the card to Connected without page reload; success and error values are cleared from the URL after the toast. |
| Connection: credential validation fail | Connections | Inline error below form: "[Platform] returned [status]. [What to do]." Form remains open for correction. |
| Trial expiring: day 10 | All authenticated surfaces | Info toast with "See plans": "4 days left on your trial. Subscribe to keep publishing." Dismissible; once per day. |
| Trial expiring: day 13 | All authenticated surfaces | Same pattern: "1 day left on your trial. Subscribe to avoid interruption." |
| Trial ended, payment due, canceled | All authenticated surfaces | Upgrade banner appears. Create choices and publish CTAs disabled with the reason. All data still visible. |
| Offline | Global | One-time toast: "You're offline. Changes won't save until you reconnect." |

## Interaction Primitives

**Primary input: keyboard + mouse.** The product does not require power-user keyboard shortcuts (unlike a task tool). The primary keyboard interactions are tab-order navigation, form submission, and WYSIWYG editing.

**Critical keyboard behaviors:**
- `Tab` order matches DOM reading order on every surface. No tab traps outside modals and dialogs.
- In modals/dialogs: `Esc` closes. Tab cycles within the modal only. `Enter` on the confirm button fires the action. Focus returns to the element that opened the dialog.
- In radio groups drawn as buttons or cards (formats, Create sub-choices, length, template): arrow keys move focus only; `Enter` or `Space` chooses. Passing over an option never saves it.
- In the notes field: `Cmd/Ctrl + Enter` submits (as an affordance for power users); the primary button is still required for mouse users. `Esc` does not clear the input — it does nothing (prevents accidental loss of long inputs).
- In WYSIWYG editor: standard text editor shortcuts (`Cmd/Ctrl + B`, `Cmd/Ctrl + I`, `Cmd/Ctrl + Z` for undo). Toolbar provides mouse access to the same actions.
- On the Campaign page: `Tab` moves through the Media tray, then each destination card top to bottom, then the publish bar.

**Banned interaction patterns:**
- Drag-to-reorder in v1. (Dropping files to upload is allowed, always with a button alternative.)
- Hover-only affordances on `sm` viewports (mobile tap reveals what desktop hover reveals). Tooltips also show on keyboard focus.
- Auto-advance (no automatic navigation after an action unless it is the only sensible next surface — e.g., submitting notes navigates to the writing screen). Publishing does not leave the Campaign page.
- Infinite scroll — all lists are paginated (Content list: 20 per page).
- Confirmation dialogs for non-destructive actions. Only destructive actions get confirms. Reversible removals use an Undo toast instead.
- Disabled controls without a written reason.

**Touch:** All interactive elements minimum 44px touch target height. Swipe gestures not used in v1.

## Accessibility Floor

Behavioral. Visual contrast is defined in `DESIGN.md § Colors` (Paper/Ink at #F9F9F6/#111111 passes WCAG AA at all type sizes; Highlighter/Ink badge passes AA; Danger/White and Success/White pass AA). Text greys lighter than Graphite (#999999, #888888, #BBBBBB) are not used for text.

- **WCAG 2.2 AA** across all surfaces. After the shared kit lands, every main page gets an axe pass, a keyboard-only pass and a screen reader pass.
- **Page announcements:** On navigation, focus moves to the page H1 so the screen reader announces it. Document titles follow "{page} | PersonnaPress": "Dashboard | PersonnaPress", "Spring launch | PersonnaPress", "Calendar | PersonnaPress".
- **Status badges:** Never rely on color alone. Badge text ("Needs review", "Published") is always present alongside color and icon.
- **Typewriter animation:** Provides `aria-live="polite"` region for the status message line. The character-reveal animation itself is `aria-hidden`; only status messages are announced.
- **Forms:** All inputs have visible labels (not placeholder-only). Hints, counters and errors are associated via `aria-describedby`; invalid fields carry `aria-invalid`. On submit, focus moves to the first invalid field.
- **Errors:** Errors that appear without a page change (save failed, approve failed, a platform refused) use `role="alert"`. Success messages are polite. Error toasts stay until dismissed.
- **Disabled controls:** use `aria-disabled` and stay focusable so the written reason is reachable.
- **Modals:** `role="dialog"` with `aria-labelledby` pointing to the dialog heading. Focus moves to the dialog on open; returns to the trigger on close, always. Destructive dialogs focus Cancel first.
- **Images:** Featured images have descriptive `alt` text generated from the article title: "AI-generated featured image for: [title]." Every media item has editable alt text; thumbnails without alt text are announced as "Image 3 of 5, no alt text", never as an empty `alt`.
- **WYSIWYG editor:** Toolbar buttons have accessible labels. Content area has `role="textbox" aria-multiline="true"` with an `aria-label` describing its purpose.
- **Calendar:** Each calendar day cell has `aria-label` including the date and post count: "June 17, 2026, 2 posts scheduled."
- **Tooltips:** show on hover and focus, dismiss with Esc, and are never the only place a reason lives (WCAG 1.4.13).
- **Sticky bars:** never cover the focused element (`scroll-padding-bottom` equal to the bar height).
- **Reduced motion:** Typewriter animation wraps in `prefers-reduced-motion` check. When reduced motion is preferred, writing feedback uses a simple "Writing..." text with a pulsing opacity only, and spinners stop; the dashed border still marks the state.

## Responsive & Platform

| Breakpoint | Behavior |
|---|---|
| `≥ lg` (1024px+) | Full left sidebar (240px). Campaign page: Media tray full width, then tabs "Article" and "Posts" (tabs only when the Campaign has an article), then destination cards in one column. The Campaign page content width is 1080px; other pages keep 720px. |
| `md` (768–1023px) | Sidebar collapses to icon-only (56px) with labels as tooltips on hover and focus. Content area expands. Campaign page as on desktop. |
| `< md` (< 768px) | Sidebar becomes slide-in drawer triggered by hamburger in top bar. Top bar: Logo, hamburger, client name, Create. Campaign page: tabs "Article", "Media", then one tab per included platform. Notes page is full-screen. Dialogs are full-screen with a sticky action bar. |

The old two-panel Campaign page (article left, posts right) is retired so posts are never squeezed next to the article (Decision D11 in the kit document).

Minimum supported browser: current major version minus 2 (Chrome, Safari, Firefox, Edge). No IE.

## Onboarding Flow

_Triggered on first login. Replaced by Dashboard on completion. One progress indicator covers all four steps. Every step has a heading, a Back button (from step 2), one "Skip this step" link and one "Finish later" link._

### Step 1: Create Your First Client

- Surface: Centered card on Paper background. No sidebar. Progress indicator: "1 of 4".
- H1 (Playfair): "Who are you writing for?"
- Body: "A Client is the brand you publish for. Start with yours."
- Form fields: Client name (required), Website URL (optional but recommended).
- Primary CTA: "Create client and read its voice"
- "Finish later" → enters main app with a default client named after the user's email prefix.
- On submit with URL: navigates to Step 2 with reading running.
- On submit without URL: navigates to Step 2 with voice questionnaire shown (not reading).

### Step 2: Your Brand Voice

- Surface: Same centered layout. Progress indicator: "2 of 4".
- If reading ran (URL provided): shows "Reading [url]..." typewriter then reveals the brand voice fields for review. User edits any field, then "Confirm brand voice."
- If no URL: shows the voice questionnaire (see Component Patterns) without its own step counter. On submit, shows "Building the brand voice..." typewriter then confirms.
- "Skip this step" → proceeds to Step 3 with an incomplete brand voice flagged.

### Step 3: Connect a Platform

- Surface: Same centered layout. Progress indicator: "3 of 4".
- Connection cards for the platforms the Client uses. "Skip this step" → Step 4.

### Step 4: Your First Notes

- Surface: Full-width notes input. Progress indicator: "4 of 4."
- H2 (Playfair): "What's on your mind this week?"
- Subtext: "Paste anything: bullet points, half-formed thoughts, a topic title. PersonnaPress writes the rest."
- Notes field (full width, min 200px height), hint "At least 20 characters."
- Primary CTA: "Write my first Campaign"
- "Finish later" → enters Dashboard with a "Write your first Campaign" nudge card.

## Key Flows

### Flow 1 — Sarah onboards and publishes her first article

_Sarah is a SaaS founder who wants to publish weekly. She just signed up via Google OAuth. No existing content. First login._

1. Sarah lands on Onboarding Step 1. She types her company name "TechFounder" and pastes her website URL.
2. She hits "Create client and read its voice." Step 2 loads with typewriter: "Reading techfounder.io... Reading 8 articles... Building the brand voice..."
3. The brand voice appears. Three tone descriptors read: "authoritative, conversational, direct." One jargon entry: "synergy." She deletes it and replaces with "leverage" (also dislikes). Clicks "Confirm brand voice."
4. Step 3 offers connections; she skips. Step 4 loads. Sarah types three bullet points about a recent product update. Clicks "Write my first Campaign."
5. Typewriter fills the screen. "Writing your article... Checking voice match... Making the featured image..." — 65 seconds.
6. **Climax:** The Campaign page loads. The Media tray shows the featured image, marked "Featured". The Article tab shows 1,150 words in her voice. The Posts tab shows her X post (274 chars) and LinkedIn post (820 chars), each with "Ready". Voice score is above threshold, so no warning shows. She edits one sentence in the article; "Saved" appears. She clicks "Approve."
7. The publish bar shows "Publish now". She has no connections yet, so the cards are replaced by one line: "Connect WordPress, X or LinkedIn to post there." She clicks it, enters her site URL and Application Password, and returns to the Campaign page. System validates: "Connected, techfounder.io."
8. She clicks "Publish now." The WordPress chip moves to Publishing, then Published. She sees "View live".
9. **Resolution:** The Campaign page shows "Published, 14 Jun 2026, 4:07 PM." Content shows her first Campaign: "Published" badge, the featured image thumbnail, and a "View live" link.

Failure at writing: Gemini returns an error after 3 retries → Campaign status Failed. Content row shows "Writing failed." with "Retry from your notes".

Failure at publish (WordPress 401): Retry panel appears on the Campaign page. "WordPress returned 401. Check your Application Password." She re-enters the password. Retry succeeds.

---

### Flow 2 — Marcus posts a product video before lunch

_Marcus is a business coach. Brand voice confirmed; Instagram and LinkedIn connected. He has a 20-second product video._

1. Marcus clicks "Create" in the sidebar and chooses "Post my media."
2. He drops the video on the upload area. Progress runs to 100%; the thumbnail shows "Processing".
3. "Choose where it goes": Instagram is ticked as "Reel", LinkedIn as "Video". A line at the foot reads "Connect X, Facebook or Threads to post there." He adds one line in "Anything to say about it?" and clicks "Write posts."
4. **Climax:** The Campaign page opens. The Media tray holds the video, "Used in: Instagram Reel, LinkedIn Video". Both destination cards are already set to their format with the video chosen; post text is being written. A minute later both cards say "Ready". He reads, changes one word, and clicks "Approve", then "Publish now".
5. The chips show Publishing, then Published, with "View live" for each. Three steps, not seven.

Failure at processing: the video is 1:1. The Instagram card says "Not ready: Reels need a vertical video (9:16). Choose another video or post it as a Story." Publish now stays disabled with "1 post is not ready" until he unticks Instagram or fixes it.

---

### Flow 3 — Marcus runs his weekly content routine

_Brand voice confirmed, WordPress and LinkedIn connected. Returning user, Tuesday morning._

1. Marcus logs in. The Dashboard shows "Nothing needs review" and, under "Going out next", nothing scheduled. Client switcher shows "Marcus Coaching" active.
2. He clicks "Create", then "Write from my notes". He types four sentences about a coaching framework he developed. 180 characters. Counter reads "180 / 10,000." He clicks "Write Campaign."
3. Typewriter. 58 seconds. The Campaign page loads. Voice score: 9/10 (no warning, above threshold).
4. He reads the article. Everything sounds right. He doesn't edit. He clicks "Approve."
5. Schedule picker: he selects Thursday, 8:00 AM. "Schedules in America/New_York." Clicks "Schedule."
6. **Climax:** The header shows "Scheduled, Thu 18 Jun, 8:00 AM." The Dashboard lists the posts under "Going out next". Marcus closes the tab. Thursday morning his phone shows LinkedIn engagement on a post he finished in 6 minutes on Tuesday.

Failure at scheduled publish: APScheduler fires at 8:00 AM. LinkedIn returns a token expiration error. Campaign status Failed; the LinkedIn connection shows "Reconnect needed". In-app notification (next login): "Thursday's LinkedIn post did not go out. Reconnect LinkedIn and retry." Retry panel on the Campaign page.

---

### Flow 4 — Jenna manages three agency clients

_Jenna runs a marketing agency. Three clients: "TechFounder," "WellnessHub," "AutoShop Pro." All brand voices confirmed, all platforms connected._

1. Jenna logs in. Dashboard shows "TechFounder" active (her last used client).
2. She opens the client switcher in the sidebar header. The menu shows all three clients. She selects "WellnessHub."
3. Dashboard reloads with WellnessHub context. "Nothing needs review" and nothing going out this week. She clicks "Create", then "Write from my notes".
4. She pastes notes from her client call about a seasonal wellness topic.
5. Writing runs. The Campaign page loads. Voice score: 7/10 — above threshold, no warning.
6. She reads and approves. Publishes immediately to WellnessHub's WordPress and LinkedIn.
7. **Climax:** Three clients' weekly content done. She switches to "AutoShop Pro" and repeats. The Calendar for each client shows that day's posts at their real times. Jenna sees the week at a glance.

Edge case — client limit reached: Jenna tries to add a fourth client. Form submission returns: "You've reached your 3-client limit on the Growth plan. Upgrade to Agency for up to 20 clients." The "See plans" button goes to Account, Plan and usage.

---

## Monetization UX

Trial state is communicated without anxiety until Day 10. After Day 10, in-app nudges are proportional: a toast notification (not a modal takeover). Only on expiry does the banner become non-dismissible and CTAs become gated. Payment due and canceled get the same banner as an ended trial.

Upgrade prompts are triggered at the moment of limit contact — not preemptively. Where a limit applies, a quiet usage line sits next to the action ("7 of 10 Campaigns used this month.") so a refusal is never a surprise. Every upgrade button is labelled "See plans" and goes to Account, Plan and usage (`/account#choose-plan`) for every user.

The Stripe Customer Portal handles payment details and invoices. Account contains: Profile (email, change password, export data, delete account), Plan and usage (current plan name, every allowance including Campaigns, Clients, images, week plans and clipping, renewal date), and Billing (a "Manage billing" link that opens the Stripe portal).
