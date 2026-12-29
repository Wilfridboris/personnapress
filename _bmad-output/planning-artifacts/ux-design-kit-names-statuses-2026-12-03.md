# Shared kit, names and statuses

Date: 2026-12-03. Author: Sally (UX). Design-only: no application code changes in this document.

Inputs: `ux-review-whole-app-2026-12-02.md` (sections 2, 3, 4, 10 and 11), `ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md` and `DESIGN.md`, `frontend/components/ui/*`, `frontend/app/globals.css`, `frontend/lib/types.ts`, `backend/app/db/repositories/models.py`, `backend/app/services/post_formats.py`.

This is step 3 and step 4 of the review's suggested order. It gives one vocabulary, one status set, one sidebar, one small kit, and the three new patterns (Create choices, Media tray, destination card) that the larger stories (sections 4, 7, 3, 8) will be written against. `EXPERIENCE.md` is updated to match (changelog line dated 2026-12-03).

Paths are relative to `frontend/` unless they start with `backend/`. Line numbers are from the current `feat/rich-media-publishing` head and are a pointer, not a contract.

Copy rules that apply to every string in this document and every string built from it:
- Brand name is PersonnaPress.
- Sentence case for every label, button, badge, tab and heading. No uppercase-tracked labels (this replaces the `label` text-transform in `DESIGN.md`).
- No em-dash, no double-dash, no exclamation marks, no emoji, no "→" appended to links.
- Icons come only from `lucide-react`. An icon never carries meaning alone: it always sits next to text, or has an accessible name.
- Hidden articles are "Hidden". Never "draft".

---

## 0. Design direction for this layer

Paper Style stays. What this layer adds is discipline, plus one memorable idea.

**The idea: proof sheets.** PersonnaPress is a press. A Campaign is a set of proofs going to different presses. Two Paper Style devices carry that, and nothing else is added:
- The **Media tray** is a contact sheet: a sunken strip of slightly darker paper (`paper-deep`) holding hard-edged thumbnails, the featured image marked with a highlighter tab.
- The **destination card** is a proof slip: one card per platform, with the ready line at the foot like a proofreader's mark ("Ready" or exactly what is missing).

**Settled versus moving.** A solid 1px border means a settled state. A dashed 1px border means something is in motion (Writing, Publishing, Processing video, Uploading, Exporting). This is the single new visual signal; it applies to status badges, media thumbnails and destination cards, so users learn it once.

Everything else is quieter than today: fewer hand-built colours, one danger red, one heading face, sentence case.

### Tokens (changes to `app/globals.css` `@theme`)

| Token | Value | Role | Change |
|---|---|---|---|
| `paper` | `#F9F9F6` | Page, sidebar, dialogs | Keep |
| `paper-deep` | `#F0F0ED` | Sunken surfaces: Media tray, read-only post text, table header | **Add** (already used raw as `bg-[#F0F0ED]` 10 times) |
| `white` | `#FFFFFF` | Cards, blog preview | Keep |
| `ink` | `#111111` | Text, borders, primary buttons, hard shadow | Keep |
| `graphite` | `#555555` | Secondary text, counters, metadata (7.0:1 on paper) | Keep |
| `border` | `#E5E5E5` | Dividers, resting card borders. Never text. | Keep |
| `highlighter` | `#FFF1B8` | Needs your action; active nav; featured marker | Keep |
| `highlight` | `#FFF1B8` | Duplicate | **Remove**; replace `bg-highlight` with `bg-highlighter` |
| `danger` | `#8B0000` | The only red: errors, destructive actions, Failed | Keep; **retire** `#C0392B`, `#cc3300`, `#B42318`, `#8B1A1A` and any `red-*`/`rose-*` classes |
| `danger-muted` | `#FEE2E2` | Background of an inline error block only | Keep |
| `success` | `#2E4F2E` | Published, Connected, Saved | Keep |
| `success-muted` | `#DCFCE7` | Not used by the kit; remove when unused | Deprecate |

Text greys `#999999`, `#888888` and `#BBBBBB` fail AA on paper (about 2.7:1, 3.4:1 and 1.9:1). Replace all text uses with `graphite`. `#BBBBBB` may stay only for non-text decoration (disabled icon strokes inside a control that also has a text reason).

Raw hex classes (`text-[#111111]` and friends, about 800 uses) move to token classes as files are touched. A lint rule (`no-restricted-syntax` on `/\[#[0-9A-Fa-f]{6}\]/` in className strings) stops new ones; existing files are migrated as each story touches them, not in one sweep.

**Type.** `font-display` (Playfair Display) is the only heading face. Tailwind's `font-serif` resolves to the browser serif, not Playfair; this is why six page headings look different. Replace `font-serif` in: `app/(app)/clients/[id]/page.tsx:61`, `components/clients/ClientDetail.tsx:326`, `components/clients/CreateClientForm.tsx:71`, `components/clients/ExpandedProfileReview.tsx:198`, `components/clients/VoiceSetupPage.tsx:413`, `components/clipping/export/ClipExportPanel.tsx:241`, `components/clipping/library/ClipsLibrary.tsx:95`, `components/clipping/library/RecordingPage.tsx:196`, `components/common/UpgradePromptModal.tsx`, `components/publishing/PlatformConnectionsClient.tsx`. Remove the `--font-heading` alias once nothing uses it (both point at Playfair).

Type scale (unchanged sizes, one change in label style):

| Role | Face | Size / line height | Weight | Notes |
|---|---|---|---|---|
| H1 page title | Playfair (`font-display`) | 2.25rem / 1.15, `-0.01em` | 700 | One per page, via `PageHeader` |
| H2 section | Playfair | 1.5rem / 1.2 | 700 | |
| H3 card title | Inter | 1rem / 1.4 | 600 | Inter, not Playfair: card titles are UI, not editorial |
| Body | Inter | 0.9375rem / 1.6 | 400 | |
| Small / meta | Inter | 0.8125rem / 1.5 | 400 | Counters, timestamps, ready lines |
| Label | Inter | 0.75rem / 1.4 | 500 | **Sentence case, no tracking** (was uppercase, 0.06em) |
| Mono | JetBrains Mono | 0.875rem / 1.7 | 400 | Notes input and machine output only. Never for labels or buttons. |

**Focus.** One focus style for every interactive element: `outline: 2px solid ink; outline-offset: 2px`. On ink surfaces (primary button pressed, upgrade banner) the outline is `white`. Inputs keep their 2px bottom border as the focus signal and also get the outline when reached by keyboard (`:focus-visible`). Focus is never removed without a replacement (WCAG 2.4.7, 2.4.11).

**Motion.** One moment of character stays: the typewriter during writing. Everything else is state change only (open, expand, confirm), 150 ms, and off under `prefers-reduced-motion` (already enforced globally in `globals.css`). Spinners (`Loader2`) stop spinning under reduced motion; the dashed border and the text still say "in progress".

---

## 1. Glossary

One name per concept. "Retire" lists what users currently see and where. Internal code names (`roadmap`, `leg`, `brain_dump`, `campaign_posts`) do not change; only what people read changes. Routes stay as they are unless noted.

| Concept | Use this name | Definition (for the spec and tooltips) | Retire (user-facing) | Where it appears now |
|---|---|---|---|---|
| Client | **Client** | A brand you publish for. Everything you make belongs to one Client. | "+ New client" (becomes "New client"); "Clients" as a top nav item | `components/layout/nav-items.ts:12`, `components/layout/ClientSwitcher.tsx` |
| Brand voice | **Brand voice** | How a Client writes: tone, phrases to use and avoid, samples. | "Brand Voice", "Brand Voice Profile", "Voice profile has been generated." | `app/(app)/clients/[id]/voice/page.tsx`, `components/clients/ClientDetail.tsx:407`, `components/clients/ClientDetailTabs.tsx:6` ("Profile & Voice") |
| Rebuild the voice | **Update brand voice** | Read the website and files again and rebuild the brand voice. | "Re-analyze", "Rescan", "Relearning", "Refresh profile" | `components/clients/ClientDetail.tsx:490`, `components/clients/VoiceSetupPage.tsx`, `components/clients/FileUploadPanel.tsx`, `components/clients/ExpandedProfileReview.tsx:230,535` (GitHub "Rescan" in `GitHubConnect.tsx` is a different action: rename to "Check again") |
| Connection | **Connection** (area: **Connections**) | A linked account PersonnaPress can post to. | "Platform Connections" | `components/publishing/PlatformConnectionsClient.tsx:180` |
| Platform | **Platform** | X, LinkedIn, Instagram, Facebook, Threads, WordPress, Webflow, GitHub Pages, Blog. Display names: "X", "LinkedIn", "Instagram", "Facebook", "Threads", "WordPress", "Webflow", "GitHub Pages", "Blog". | "Facebook Page" as a platform name (the account line says "Facebook, Acme page"); "Headless Blog" | `components/ui/PlatformIcon.tsx`, `app/(app)/campaigns/[id]/approval-panel.tsx` |
| Notes | **Notes** | What you start a Campaign with: rough text, bullet points, a spoken memo. | "Brain Dump", "brain dump" | `app/(app)/campaigns/new/page.tsx:355` (H1), `:554` (aria-label), `components/campaigns/VoiceBrainDump.tsx`, onboarding step 3. See Decision D1. |
| Campaign | **Campaign** | One piece of work from one starting point (notes, media, a clip or a week plan). Holds an optional article and one post per platform. | "Social Campaign", "Campaign Review", "Untitled post", "Generation Failed" | `app/(app)/campaigns/[id]/ApprovalGateClient.tsx:28-35`, `app/(app)/campaigns/[id]/page.tsx` (title), `components/campaigns/CampaignList.tsx`, `components/calendar/ContentCalendar.tsx` ("Untitled post" becomes "Untitled Campaign") |
| Campaign page | **Campaign page** | Where you review, edit, approve and publish one Campaign. | "Approval Gate" (spec only) | `EXPERIENCE.md` |
| The Calendar's list | **Needs your attention** | Every Campaign that waits for the person: Needs review, Partly published, or with a post that May be live. | "Waiting for review" (it also lists Campaigns that are past review) | `components/calendar/ReviewList.tsx` |
| A time for each post | **Different times**; what comes next: **Goes out next**; a time that has passed: **Was due**; without a time: **No time yet**; being sent: **Publishing now**; the Blog once its time has come: **Goes live any moment**. Buttons: **Change time**, **Save time**, with several **Change times**, **Save times** | The switch in the schedule panel that gives each post and the Blog its own time. A Campaign that is partly out while the rest waits keeps the badge Scheduled and says in words what is out, what failed and what goes out next. | "Separate schedules", "Run", "Queue", "Pending" | `components/campaigns/SchedulePicker.tsx`, `lib/campaignRuns.ts`, `lib/contentList.ts` |
| Post | **Post** | What goes to one platform in one format (a `campaign_posts` row). | "leg", "social post" in buttons ("Save social posts") | `components/campaigns/SocialPostEditors.tsx`, `app/(app)/campaigns/[id]/approval-panel.tsx` |
| Format | **Format** | The shape of a post: Post, Poll, Thread, Carousel, Multi-image, Story, Document, Reel, Video. | "Feed" as a label (see D2) | `components/campaigns/FormatSelector.tsx:7-17`, `backend/app/services/post_formats.py:FORMAT_DISPLAY_NAMES` |
| Post text | **Post text** | The words of a post. | "Caption" and "Description" when they mean post text | `components/campaigns/MediaItemsManager.tsx` ("Save caption"), `components/campaigns/LegVideoPicker.tsx`, `components/campaigns/MediaFormatPreview.tsx`, `components/campaigns/VideoFormatPreview.tsx` |
| Captions | **Captions** | Words burned into a video clip. Only this meaning. | | `components/clipping/captions/*` (keep) |
| Alt text | **Alt text** | Description of an image for people who cannot see it. | "Caption" when it means alt text | `components/campaigns/MediaItemsManager.tsx` |
| Media | **Media** (on the Campaign page: **Media tray**) | Images and videos attached to a Campaign. | "image pool", "video pool", "Media manager" | `components/campaigns/MediaItemsManager.tsx`, `components/campaigns/CampaignVideoPanel.tsx`, `components/campaigns/ImagePanel.tsx` |
| Featured image | **Featured image** | The Campaign's lead image: the article's header and the default image for single-image posts. | | `components/campaigns/ImagePanel.tsx` |
| Article | **Article** | A long-form piece in the Blog. In a Campaign, the article is the blog part. | "blog post" as a noun in buttons and headings | `app/(app)/campaigns/new/page.tsx:483-485` ("Blog post, social posts, and featured image") |
| Blog | **Blog** | The area that holds articles. | "My Blog", "Article Manager", "Headless Blog", "delivery API" (developer section becomes "Blog API") | `components/layout/sidebar.tsx:32`, `components/layout/MobileDrawer.tsx`, `app/(app)/blog/blog-list.tsx`, `app/(app)/campaigns/[id]/approval-panel.tsx`, `app/(app)/blog/[id]/article-editor.tsx` |
| Search description | **Search description** | The article summary search engines show. | "Description" in the article editor | `app/(app)/blog/[id]/article-editor.tsx` |
| Plan My Week | **Plan My Week** (the feature, a proper name) | Makes a week of posts from one brief. | "Roadmap", "Week Planning", "Plan My Week with Content" | `app/(app)/roadmap/page.tsx`, `app/(app)/roadmap/[id]/review/page.tsx` (metadata titles) |
| Week plan | **Week plan** | One output of Plan My Week: a set of posts across a week. | "Roadmap", "plan" alone (collides with the subscription plan; see D3) | `components/roadmap/RoadmapListClient.tsx`, `components/roadmap/RoadmapReviewClient.tsx:30` ("This plan is already scheduled.") |
| Recording | **Recording** | A long video you open in Clips to cut into clips. | "source video", "source recording" | `components/clipping/library/RecordingPage.tsx`, `components/clipping/OpenRecording.tsx` |
| Clip | **Clip** (area: **Clips**) | A short piece of a recording. | "Accept" / "Accepted" as clip actions (become "Keep" / "Kept") | `components/clipping/ClipReviewList.tsx:19-21`, `components/clipping/ClipReviewWorkspace.tsx:239` |
| Content | **Content** | The list of every Campaign for the active Client (route `/campaigns`). | "Campaigns" as the list page title | `app/(app)/campaigns/page.tsx:8,17` |
| Subscription plan | **Plan** (on the Account page: **Plan and usage**) | Starter, Growth or Agency. | "Current trial" after the trial ended; three upgrade destinations | `app/(app)/account/PlanPickerClient.tsx:114`, `components/roadmap/PlanMyWeekClient.tsx:314,509`, `app/(app)/campaigns/new/page.tsx:446` |
| Upgrade action | **See plans** | Always goes to `/account#choose-plan`. | "Upgrade", "Upgrade now", links to `/pricing` from inside the app | same files as above, `components/common/UpgradePromptModal.tsx` |
| AI app | **AI app** | The product a person uses to talk to an AI: Claude, ChatGPT, Grok Build (Cursor). | "MCP client", "integration" | `app/(app)/account/ai-agents` (added 2026-12-24, Epic 35) |
| Agent | **Agent** (area: **AI agents**) | The AI working in the account through an AI app. | "bot" | same |
| Access token | **Access token** | A password for one AI app. | "API key", "secret" | same. Blog API tokens are a different thing and keep their name. |
| Access levels | **Draft only** / **Full access** | What an agent may do. Draft only cannot publish. "Draft only" is a level name; a Campaign an agent makes still shows Needs review, and hidden articles are still Hidden. | "scope", "read/write" | `lib/aiAgents.ts` |
| Connected app | **Connected app** | An AI app that signed in. | "connection" (that is a platform) | arrives with 35-5 |
| Destination | (internal design term only) | The platform and account a post goes to. Users see the platform and account name, never the word "destination". | | |

Page titles inside the app use the glossary noun ("Content", "Blog", "Clips", "Plan My Week", "Brand voice"). The [Feature] + [Action] + [Platform] rule applies to the public feature pages, not to app page titles.

Verb pairs keep one name through the flow: "Approve" / "Approved", "Schedule" / "Scheduled", "Publish now" / "Published", "Keep" / "Kept", "Hide" / "Hidden", "Reject" / "Rejected", "Retry" / "Publishing again".

---

## 2. One status set

One component (`StatusBadge`, section 4.2), one mapping per object. The badge label is always the text below; colour and icon only reinforce it.

### 2.1 Visual families

Five families. A status belongs to exactly one. Badge size: 22px tall (sm) or 26px (md), padding `2px 8px`, radius 2px, label type (Inter 12px 500, sentence case), icon 12px before the text.

| Family | Meaning | Treatment | Contrast |
|---|---|---|---|
| **Act** | You need to do something | `highlighter` fill, 1px solid `ink` border, `ink` text | 17:1 |
| **Moving** | The system is working; wait | `paper` fill, 1px **dashed** `ink` border, `ink` text, `Loader2` icon (spins unless reduced motion) | 18:1 |
| **Waiting** | Settled, nothing to do yet | `white` fill, 1px solid `ink` border, `ink` text | 18.9:1 |
| **Done** | Finished well | `success` fill, no border, `white` text | 9.6:1 |
| **Problem** | Failed; needs a fix | `danger` fill, no border, `white` text | 10.2:1 |
| **Closed** | Will not happen | transparent, 1px solid `border`, `graphite` text with line-through | 7.0:1 |

Partly published is a Problem-family colour on a Done fact, so it is its own row below: `white` fill, 1px solid `danger` border, `danger` text, `TriangleAlert` icon.

### 2.2 Campaign

Backend: `CampaignStatus` in `backend/app/db/repositories/models.py:38` (`pending_approval | approved | published | rejected | failed | partially_published`), plus `generation_job_status` and `publish_job.status` (`pending | scheduled | in_progress | complete | failed`, see `backend/app/db/repositories/jobs.py:125`) and `scheduled_at` on `Campaign` (`lib/types.ts:537-580`).

Derive the display status in one helper, `campaignDisplayStatus(campaign)` in `lib/status.ts`, first match wins:

| # | Condition | Label | Family | Icon |
|---|---|---|---|---|
| 1 | `generation_job_status` in `pending`, `in_progress` | **Writing** | Moving | `Loader2` |
| 2 | `publish_job.status` in `pending`, `in_progress` | **Publishing** | Moving | `Loader2` |
| 3a | `status = failed`, and every post that is not out is in `unknown_result_platforms` (sent, no answer) | **May be live** (badge only, `campaignBadgeStatus`; the line under the title asks the question) | Act | `Eye` |
| 3 | `status = failed` | **Failed** | Problem | `CircleAlert` |
| 4 | `status = partially_published` | **Partly published** | Partly | `TriangleAlert` |
| 5 | `status = published` | **Published** | Done | `CircleCheck` |
| 6 | `status = rejected` | **Rejected** | Closed | `CircleSlash` |
| 7 | `status = approved` and `publish_job.status = scheduled` (or `scheduled_at` in the future) | **Scheduled** | Waiting | `Clock` |
| 8 | `status = approved` | **Approved** | Waiting | `Check` |
| 9 | `status = pending_approval` | **Needs review** | Act | `Eye` |

The badge never carries the reason. A line under the title does: "Writing failed. Retry from your notes." or "Publishing failed on LinkedIn: reconnect LinkedIn and retry." (replaces "Generation Failed" in `ApprovalGateClient.tsx:34`).

"Scheduled" now means one thing only: a timed publish exists. Next to the badge, show the time with its year: "Scheduled, Thu 18 Jun 2026, 9:00 AM" (one formatter for every time in the app, `formatDateTime` in `lib/status.ts`). The Blog has its own time: a Campaign is also Scheduled while only its Blog waits.

Content list filter options (replaces `components/campaigns/CampaignList.tsx:17-22`): All, Needs review, Approved, Scheduled, Published, Partly published, Failed, Rejected. ("Writing" and "Publishing" are transient; they show in the list but are not filters.)

### 2.3 Post (one platform, one format)

Backend: `CampaignPostStatus` (`pending | published | failed`, `models.py:67`) plus the Campaign status.

| Condition | Label | Family |
|---|---|---|
| Platform connected, no post row or not selected | **Not included** | Closed, without line-through (it is a choice, not a refusal) |
| `pending`, Campaign shows Writing | **Writing** | Moving |
| `pending`, a format draft job is running for this post | **Writing** | Moving |
| `pending`, the selected video is not `ready` | **Processing video** | Moving |
| `pending`, Campaign Publishing and this platform is in the run | **Publishing** | Moving |
| `pending`, Campaign Needs review / Approved / Scheduled | same label as the Campaign | same family |
| `published`, or the platform is in the Campaign's `published_platforms` (a plain X Post can have no row) | **Published** (with "View live" link from `permalink`) | Done |
| The platform is in the Campaign's `unknown_result_platforms` (sent, no answer) | **May be live**; the card asks "It is live" or "Post again anyway" | Act |
| `failed` | **Failed** | Problem |

Readiness is not a status. It is the ready line on the destination card (section 6.3).

### 2.4 Week plan

Backend: `RoadmapStatus` (`pending | generating | ready | approved | failed`, `models.py:13`; `lib/types.ts:404`).

| Backend | Label | Family | Replaces |
|---|---|---|---|
| `pending`, `generating` | **Writing** | Moving | "Generating" (`RoadmapListClient.tsx:11-12`) |
| `ready` | **Needs review** | Act | "Ready to review" (`:13`) |
| `approved` | **Approved** | Waiting | "Scheduled" (`:14`), which wrongly meant approved |
| `failed` | **Failed** | Problem | (`:15`) |

Next to an Approved week plan, a count line carries the detail: "12 posts scheduled, 3 published". The posts inside a plan use the Campaign mapping (section 2.2), with `scheduled_for` treated as the scheduled time.

### 2.5 Clip and recording

Clip review (`ClipStatus`, `models.py:687`):

| Backend | Label | Family |
|---|---|---|
| `suggested` | **To review** | Act |
| `accepted` | **Kept** | Waiting |
| `discarded` | **Discarded** | Closed |

Clip export (export target state in `components/clipping/export/*`): **Exporting** (Moving), **Exported** (Waiting), **Export failed** (Problem). A clip used by a Campaign shows a link, not a badge: "In a Campaign: Spring launch" linking to the Campaign page.

Recording (`SourceRecordingStatus`, `models.py:510`):

| Backend | Label | Family |
|---|---|---|
| `created`, `audio_uploading` | **Uploading** | Moving |
| `audio_ready` | **Ready to transcribe** | Act |
| `transcribing` | **Transcribing** | Moving |
| `transcribed` | **Transcribed** | Waiting |
| `transcription_failed`, `failed` | **Failed** | Problem |
| `audio_expired` | **Audio expired** | Closed (no line-through); action "Open the file again" |

### 2.6 Article

Backend: `ArticleStatus` (`published | hidden`, `models.py:47`) plus `scheduled_at`. First match wins.

| Backend | Label | Family | Icon |
|---|---|---|---|
| `published` | **Published** | Done | `CircleCheck` |
| `hidden` with a `scheduled_at` | **Scheduled** | Waiting | `Clock` |
| `hidden` | **Hidden** | Waiting | `EyeOff` |

Next to Scheduled, the Blog list shows the time: "Goes out Tue 5 Jan 2027, 9:00 AM". It reads "Scheduled for" with "Its Campaign needs review" while its Campaign holds it, and "Was due" once the time has passed.

Replaces the local `StatusBadge` in `app/(app)/blog/blog-list.tsx:22-37`. Never "Draft".

### 2.7 Connection

Backend today: `PlatformConnectionStatus.connected: boolean` (`lib/types.ts:701`). The two middle states need new backend fields (token expiry, granted scopes); until then only Connected and Not connected render.

| Condition | Label | Family |
|---|---|---|
| `connected = true` | **Connected** | Done |
| token expired or refresh failed (new field) | **Reconnect needed** | Act |
| a required scope is missing (new field) | **Missing permission** | Act |
| `connected = false` | **Not connected** | Closed, no line-through |

Replaces the text states in `components/publishing/PlatformConnectionCard.tsx:240,271,282`.

### 2.8 Subscription

Backend: `SubscriptionStatus` (`trialing | active | canceled | past_due | trial_expired`, `lib/types.ts:1`).

| Backend | Label | Family |
|---|---|---|
| `trialing` | **Trial, 9 days left** | Waiting |
| `active` | **Active** | Done |
| `past_due` | **Payment due** | Act |
| `canceled` | **Canceled** | Closed, no line-through |
| `trial_expired` | **Trial ended** | Problem |

Replaces `components/ui/SubscriptionStatusBadge.tsx` (uppercase labels) and "Current trial" in `app/(app)/account/PlanPickerClient.tsx:114` when the trial has ended.

### 2.9 Access

What an AI app's access token (and, from 35-5, a signed-in app) shows. Added 2026-12-24, Epic 35. Mapping: `accessDisplayStatus` in `lib/status.ts`.

| Condition | Label | Family |
|---|---|---|
| active, more than 7 days left or no expiry | no badge | |
| 7 days or less left | **Expires soon** | Act |
| past its date | **Expired** | Closed, no line-through |
| revoked | **Revoked** | Closed, no line-through |

The access level (Draft only, Full access) is not a status: it is a bordered text tag in the style of the `ChoiceGroup` badge.

---

## 3. Sidebar and navigation

```
+----------------------------+
| [Client switcher: Acme  v] |   56px header (existing)
|                            |
| [ + Create              ]  |   primary button, full width
|                            |
|  Dashboard                 |   LayoutDashboard
|  Content                   |   Files
|  Calendar                  |   CalendarDays
|  Clips                     |   Scissors
|  Blog                      |   BookOpen
|  Plan My Week              |   CalendarRange
|  Analytics                 |   BarChart3
|  -------------------------  |
|  Acme                      |   group label = active Client name (graphite, small)
|  Client                    |   Building2   /clients/{id}  (tabs: Profile, Brand voice, Connections)
|                            |
|  (spacer)                  |
|  Help                      |   CircleHelp  /account/support
|  Account                   |   UserRound   /account
+----------------------------+
```

| Item | Route | Current state | Change |
|---|---|---|---|
| Create | opens the Create dialog (section 5) | none | **Add**. Primary button style, `Plus` icon. Keyboard shortcut: none (no hidden power-user affordances). |
| Dashboard | `/dashboard` | exists | Becomes a summary: "Needs review" (up to 5 Campaigns), "Going out next" (next 5 scheduled posts), "Recent results" (last 5 published with "View live"). Not a second full list. |
| Content | `/campaigns` | no nav item | **Add**. Page H1 "Content". |
| Calendar | `/calendar` | exists | No change in this step. |
| Clips | `/clients/{id}/clips` | client-scoped item | Move into the main group; still client-scoped. |
| Blog | `/articles` | "My Blog" | **Rename** to "Blog". |
| Plan My Week | `/roadmap` | exists | Icon changes from `CalendarDays` (clashes with Calendar) to `CalendarRange`. |
| Analytics | `/analytics` | exists | No change. |
| Client | `/clients/{id}` | "Clients" (list) | **Replace**. One item for the active Client with three tabs: Profile, Brand voice, Connections (`ClientDetailTabs.tsx` goes from 2 tabs to 3). The client list moves to the switcher: "All clients" and "New client" at the foot of its menu. |
| Connections | `/clients/{id}/connections` | separate item | **Remove** as a nav item; it is the Connections tab. Deep links keep working. |
| Help | `/account/support` | exists | No change. |
| Account | `/account` | gear icon `Settings` | **Icon** becomes `UserRound`. Sections: Profile (email, change password, export data, delete account), Plan and usage, Billing. Anchor ids: `#profile`, `#choose-plan`, `#billing`. |
| Settings | none | already removed | Nothing points to `/settings`; legal pages point to `/account#profile`. |

Implementation: `components/layout/nav-items.ts` becomes the single source for the desktop sidebar (`sidebar.tsx`), the collapsed sidebar and the mobile drawer (`MobileDrawer.tsx`), which today hard-code "My Blog", "Connections" and "Clips" separately (`sidebar.tsx:29-48`).

Active item: `nav-item-active` (highlighter fill, 2px ink left border) plus `aria-current="page"`. The Client item is current on every `/clients/{id}/*` route except Clips.

Collapsed sidebar (768 to 1023px, 56px wide): icons only. Each icon link has `aria-label` equal to its text label, and shows a `Tooltip` (section 4.12) on hover **and** on keyboard focus, dismissible with Esc (WCAG 1.4.13). Create becomes a 44px square ink button with the `Plus` icon and the same tooltip.

Mobile (below 768px): the drawer lists the same items in the same order. The top bar gains a 44px "Create" icon button (`Plus`, `aria-label="Create"`) beside the hamburger. The trial banner sits inside the shell, above the page header, not under the fixed bars (fixes review item 22).

Breadcrumbs are not added. Every page that is not top level gets a back link in `PageHeader`: "Back to Content", "Back to Blog", "Back to Clips", "Back to Plan My Week", "Back to Client".

---

## 4. Shared kit

Lives in `components/ui/`. Pages move onto it as they are touched (review section 10). Each component lists its props, states, what it replaces, and the accessibility requirements built in, so a page using the component meets them without extra work. Target: WCAG 2.2 AA.

Order of build: 4.1 Button, 4.2 StatusBadge, 4.4 Dialog, 4.7 Field, 4.8 Toast, then the rest. 4.1 to 4.4 unblock the Campaign page work.

### 4.1 `Button`

Extends `components/ui/Button.tsx`.

| Prop | Type | Default | Notes |
|---|---|---|---|
| `variant` | `primary \| secondary \| danger \| quiet` | `primary` | `quiet`: no border, ink text, underline on hover; for "Disconnect", "Cancel" in dense rows |
| `size` | `sm \| md \| lg` | `md` | Heights 32 / 40 / 48px on desktop; **every size is at least 44px tall below `md`** |
| `loading` | boolean | false | Shows `Loader2` before the label, sets `aria-busy`, blocks clicks, keeps width |
| `loadingLabel` | string | label | E.g. "Approving" |
| `href` | string | | Renders a Next `Link` with button styling; `variant` still applies |
| `iconStart`, `iconEnd` | `LucideIcon` | | Always `aria-hidden`; the label carries the name |
| `iconOnly` | boolean | false | Requires `aria-label`; 44x44 square at every breakpoint |
| `disabledReason` | string | | Renders the reason as small text under the button, linked by `aria-describedby`. Uses `aria-disabled="true"` instead of `disabled` so keyboard users can still reach it and hear why. |
| `fullWidth` | boolean | false | |

States: rest, hover, active (primary loses its shadow and moves 2px down and right, the "pressed into paper" feel), focus-visible (2px ink outline, 2px offset), loading, disabled (40% opacity, no shadow, reason shown).

One primary per surface (DESIGN.md rule) is a review check, not enforced in code.

Replaces: about 48 hand-copied primary styles and most of the 226 hand-written buttons. Start with the files that copy the hard shadow by hand: `app/(app)/dashboard/page.tsx`, `app/(app)/campaigns/page.tsx`, `app/(app)/campaigns/[id]/approval-panel.tsx`, `app/(app)/blog/[id]/article-editor.tsx`, `components/campaigns/CampaignList.tsx`, `CampaignVideoPanel.tsx`, `MediaItemsManager.tsx`, `MediaFormatPreview.tsx`, `FormatDraftPreview.tsx`, `DocumentSlidePreview.tsx`, `BlogEditor.tsx`, `components/clients/ClientCard.tsx`, `CreateClientForm.tsx`, `components/clipping/*` (11 files), `components/roadmap/PostCard.tsx`, `RoadmapListClient.tsx`, `components/publishing/GitHubConnect.tsx`, `components/analytics/MetricsSummaryCards.tsx`, `PlatformUnavailableState.tsx`, `app/(auth)/reset-password/ResetPasswordClient.tsx`.

Accessibility: 2.4.7 focus visible, 2.5.8 target size (44px on touch), 4.1.2 name/role/value (`aria-busy`, `aria-disabled`), 1.4.11 non-text contrast (secondary border ink on paper 18:1).

### 4.2 `StatusBadge`

Replaces `components/ui/StatusBadge.tsx` and `components/ui/SubscriptionStatusBadge.tsx`.

```ts
type StatusDomain = "campaign" | "post" | "plan" | "clip" | "export" | "recording" | "article" | "connection" | "subscription";
interface StatusBadgeProps {
  domain: StatusDomain;
  status: string;        // display key from lib/status.ts, e.g. "needs_review"
  size?: "sm" | "md";    // default "sm"
  detail?: string;       // e.g. "Thu 18 Jun 2026, 9:00 AM" for Scheduled; rendered after the label
  className?: string;
}
```

`lib/status.ts` holds the mapping tables of section 2 and the derive helpers (`campaignDisplayStatus`, `postDisplayStatus`, `planDisplayStatus`, `recordingDisplayStatus`, `subscriptionDisplayStatus`). Pages pass backend objects to a helper and the result to the badge; no page holds its own `STATUS_CONFIG`.

Replaces: `app/(app)/campaigns/[id]/ApprovalGateClient.tsx:28-35`, `app/(app)/blog/blog-list.tsx:22-37`, `components/roadmap/RoadmapListClient.tsx:10-19`, `components/ui/SubscriptionStatusBadge.tsx`, `components/clipping/ClipReviewList.tsx:19-21`, the connected text in `components/publishing/PlatformConnectionCard.tsx`, the header label in `components/publishing/RetryPanel.tsx:92`, the filter labels in `components/campaigns/CampaignList.tsx:17-22`. The `pr_open` variant becomes a link ("Pull request open") next to the badge, not a status.

Accessibility: text always present (1.4.1 use of colour). The badge is a `span`, not a live region; when a status changes on screen, the page's `SaveStatus` or `Toast` announces it, so badges in long lists do not chatter. Moving badges stop the spinner under reduced motion (2.3.3). Line-through on Closed is decorative; the word ("Rejected") carries the meaning.

### 4.3 `EmptyState`

```ts
interface EmptyStateProps {
  icon?: LucideIcon;
  title: string;          // "No Campaigns yet."
  body?: string;          // one sentence: what to do next
  action?: ButtonProps;   // one primary
  secondaryAction?: ButtonProps;
  variant?: "page" | "inline";   // page: centred block, title as h2; inline: left-aligned row inside a card
  headingLevel?: 2 | 3;
}
```

Layout: `page` sits in a 1px dashed `border` box (nothing there yet; the dashed edge reads as "space to fill") with 48px padding, centred text (the one allowed centring, per DESIGN.md). `inline` is one line of graphite text plus a quiet action.

Replaces: `app/(app)/dashboard/DashboardEmptyState.tsx`, `components/campaigns/CampaignList.tsx:116`, `app/(app)/blog/blog-list.tsx:74`, `components/clipping/library/ClipsLibrary.tsx:151`, `components/clipping/ClipReviewWorkspace.tsx:340`, `components/calendar/ContentCalendar.tsx:423,517`, `components/roadmap/RoadmapReviewClient.tsx:372`, `components/roadmap/WeekGrid.tsx:228`, `components/roadmap/RoadmapListClient.tsx`, `components/analytics/PostMetricsTable.tsx:178`, `components/publishing/DeliveryTokensCard.tsx`.

Copy (all empty states):

| Where | Title | Body | Action |
|---|---|---|---|
| Content | No Campaigns yet. | Start from notes, media, a recording or a week plan. | Create |
| Dashboard, nothing to review | Nothing needs review. | New Campaigns appear here when they are written. | Create |
| Blog | No articles yet. | Articles come from Campaigns with a blog part. | New article |
| Clips | No recordings yet. | Open a long video to find clips in it. | Open a recording |
| Calendar, month | Nothing scheduled this month. | Approve and schedule a Campaign to see it here. | Go to Content |
| Calendar, Needs your attention | Nothing needs your attention. | | |
| Plan My Week | No week plans yet. | Plan a week of posts from one brief. | Plan my week |
| Analytics filter | No posts match this filter. | | Clear filters |

Accessibility: the heading level fits the page outline; icon `aria-hidden`; not announced (it is page content).

### 4.4 `Dialog` and `ConfirmDialog`

Extends `components/ui/Modal.tsx` and `ConfirmModal.tsx` (rename exports to `Dialog` and `ConfirmDialog`; keep the old names as aliases until migration ends).

`Dialog` changes:
- **Focus return is automatic.** On open, store `document.activeElement`; on close, focus it (or `triggerRef` if given; if neither is in the DOM, focus the page H1). This fixes the missing return in the blog editor, video panel, media manager, tokens and connections dialogs (review section 11) without each caller wiring a ref.
- `size`: `sm` (400px), `md` (512px, today's `max-w-lg`), `lg` (720px) for pickers such as "Choose from media".
- `variant`: `dialog` (centred) or `sheet` (from the right on desktop, full screen below `md`), so the week editor drawer and the client switcher sheet use the same focus trap.
- Keeps: `role="dialog"`, `aria-modal`, `aria-labelledby`, Esc closes, Tab trapped, scroll lock, mobile full-screen with sticky actions (`data-modal-actions`).

`ConfirmDialog` adds:

| Prop | Purpose |
|---|---|
| `consequences: string[]` | Exactly what is removed or changed, as a list: "12 Campaigns", "The brand voice and its samples", "3 connections and their tokens" |
| `irreversible: boolean` | Appends "This cannot be undone." as the last line, in ink, not graphite |
| `confirmLabel` | Verb plus object: "Delete Acme", "Revoke token", never "Yes" or "OK" |
| `tone: "default" \| "danger"` | `danger` uses the danger button and puts focus on **Cancel** first (a stray Enter does not destroy) |
| `typeToConfirm?: string` | For deleting a Client or the account: the confirm button stays disabled until the name is typed |

Replaces: the hand-built dialogs in `components/campaigns/RevoiceButton.tsx`, `components/common/UpgradePromptModal.tsx`, `components/layout/ClientSwitcher.tsx` (sheet), `components/roadmap/WeekGrid.tsx` (drawer); the native `window.confirm` in `components/publishing/DeliveryTokensCard.tsx:253` (becomes a `ConfirmDialog`: "Close without copying the token?", consequences "You will not be able to see this token again.", confirm "Close anyway"); the two contradicting re-analyze dialogs (one `ConfirmDialog` for "Update brand voice": "The current brand voice stays until the new one is ready.").

Accessibility: 2.4.3 focus order, 2.1.2 no keyboard trap (Esc always exits), 2.4.11 focus not obscured (sticky action bar never covers the focused field: the panel scrolls the field into view above it), 4.1.2.

### 4.5 `PageHeader`

```ts
interface PageHeaderProps {
  title: string;                         // H1, Playfair
  subtitle?: string;                     // one line, graphite
  back?: { href: string; label: string }; // "Back to Content"
  status?: React.ReactNode;              // a StatusBadge, sits right of the title on desktop, under it on mobile
  actions?: React.ReactNode;             // at most one primary and two secondary
  meta?: React.ReactNode;                // e.g. "Saved" status, scheduled time
}
```

Layout: back link (small, `ArrowLeft` icon, text) on its own line; then title row; then subtitle. 32px bottom margin. Title wraps; never truncates.

Replaces: every page H1 written by hand (about 20 files), including the six `font-serif` headings listed in section 0, `app/(app)/campaigns/page.tsx:17`, `app/(app)/dashboard/page.tsx:17`, `app/(app)/campaigns/new/page.tsx:355`, `components/roadmap/RoadmapListClient.tsx:57`, `components/roadmap/PlanMyWeekClient.tsx:399`.

Accessibility: exactly one `h1` per page (1.3.1); on client-side navigation, focus moves to the H1 (`tabIndex={-1}`) so screen readers announce the new page (the spec's "page announcements" rule); the document title follows "{title} | PersonnaPress" (2.4.2).

### 4.6 `Card`

Extends `components/ui/Card.tsx`.

| Prop | Values | Notes |
|---|---|---|
| `as` | `div \| article \| section \| li` | Lists of cards are real lists |
| `tone` | `default \| active \| sunken \| moving \| problem` | `sunken`: `paper-deep` fill, no shadow. `moving`: dashed ink border. `problem`: 1px danger border. |
| `interactive` | boolean | Whole card clickable through **one** link (the title link stretched over the card). Hover and focus-within show the hard shadow. No nested interactive elements inside the stretched area except those raised above it with `relative z-10`. |
| `padding` | `sm \| md \| lg` | 12 / 16 / 24px |

Replaces: hand-built bordered boxes in `components/clients/ClientCard.tsx`, `components/roadmap/PostCard.tsx`, Campaign rows in `components/campaigns/CampaignList.tsx`, connection cards in `components/publishing/PlatformConnectionCard.tsx`, `components/publishing/PlatformConnectionsClient.tsx` (Meta grouped card) and `components/publishing/GitHubConnect.tsx`.

Accessibility: a clickable card has one accessible name (the title link), not the whole card's text (2.4.4); `focus-within` shows the same outline as hover so keyboard users see which card is active (2.4.7).

### 4.7 `Field`, `FieldError` and `InlineAlert`

`Field` wraps a label, control, hint and error:

```ts
interface FieldProps {
  id: string;
  label: string;          // always visible; never placeholder-only
  hint?: string;          // "At least 20 characters."
  error?: string;         // set by validation
  counter?: { value: number; max: number; warnAt?: number }; // "312 / 2,200"
  required?: boolean;     // adds "(required)" in the label text, not an asterisk alone
  children: React.ReactElement; // Input, textarea, select
}
```

It sets `aria-describedby` (hint, counter, error), `aria-invalid` when `error` is set, and `aria-required`. The counter turns danger at the `warnAt` threshold (95% by default) and says so in text when over: "12 characters over".

`FieldError`: danger text, `CircleAlert` icon, 13px, directly under the control. Not a live region itself; on submit, focus moves to the first invalid field, which announces the error through `aria-describedby`. Forms with more than three fields also show an error summary at the top (`InlineAlert`, linking to each field).

`InlineAlert` is for errors that do not belong to one field (save failed, approve failed, a platform refused):

```ts
interface InlineAlertProps {
  tone: "danger" | "info" | "act";  // danger: danger-muted fill + danger border; act: highlighter fill
  title?: string;
  children: React.ReactNode;        // what happened and how to fix it
  action?: ButtonProps;             // "Retry", "Reconnect LinkedIn"
  live?: boolean;                   // default true for danger: role="alert"
}
```

Replaces: the five different error reds; the unannounced errors in `components/roadmap/PlanMyWeekClient.tsx`, `components/roadmap/StickyApproveFooter.tsx`, `components/roadmap/PostEditPanel.tsx` and the Meta page picker in `components/publishing/PlatformConnectionsClient.tsx`; the toast-only readiness errors on the Campaign page.

Accessibility: 3.3.1 error identification, 3.3.3 error suggestion (copy names the fix), 1.3.1 labels, 4.1.3 status messages (`role="alert"` only for errors that appear without a page change).

### 4.8 `Toast`

`components/ui/Toast.tsx` already splits errors (assertive) from other toasts (polite) and pauses on hover and focus. Remaining work:
- Durations: info and success 6 s; errors stay until dismissed (an error is not something to miss).
- Placement: any sticky footer (publish bar, approve footer, Plan My Week footer) sets `--toast-bottom` through a shared `useStickyFooter()` hook instead of each page doing it by hand, so toasts never cover a footer.
- The trial reminder (`components/layout/TrialNudgeToast.tsx`) becomes a normal `info` toast with an action "See plans", shown once per day, not a second toast system.
- Copy: past tense, names the object: "Approved. Scheduled for Thu 18 Jun 2026, 9:00 AM.", "Article hidden.", "Removed from this week plan. Undo".
- Undo action for reversible removals (week plan post removal, clip discard): toast with "Undo" action, 10 s, pauses on hover and focus.

Accessibility: 4.1.3 status messages; 2.2.1 timing adjustable (pause on hover and focus, errors persist); close button 44px (already).

### 4.9 `Skeleton`, `loading.tsx` and `error.tsx`

`Skeleton` stays. Add `SkeletonText` (n lines), `SkeletonRow` (thumbnail plus two lines, for Content and Blog lists) and `SkeletonCard`. Replace the 17 hand-made `animate-pulse` placeholders with these.

Add `loading.tsx` and `error.tsx` to each main section: `dashboard`, `campaigns`, `campaigns/[id]`, `articles`, `calendar`, `clients/[id]`, `clients/[id]/clips`, `roadmap`, `analytics`, `account`. Only `clients/loading.tsx` exists today.

`error.tsx` renders `ErrorState`: H2 "This page did not load.", one line with the error's plain meaning when known, buttons "Try again" (calls `reset`) and "Go to Dashboard". No stack traces.

Accessibility: skeleton containers carry `aria-busy="true"` and one visually hidden "Loading Content" text; skeleton blocks are `aria-hidden`.

### 4.10 `ChoiceGroup`

A radio group drawn as option cards or segmented buttons. Generalises the pattern already built in `components/campaigns/FormatSelector.tsx` (roving tabindex; arrows move focus only; Enter, Space or click chooses; nothing saves while passing over).

```ts
interface ChoiceGroupProps<T extends string> {
  label: string;                       // visible legend
  options: { value: T; label: string; hint?: string; icon?: LucideIcon; disabledReason?: string; badge?: string }[];
  value: T | null;
  onChange: (value: T) => void;
  layout?: "segmented" | "cards";      // segmented: one row; cards: stacked with hints
  disabled?: boolean;
  disabledReason?: string;             // shown under the group, e.g. "Format is locked while the video is processing."
}
```

Selected option: ink border 2px, highlighter fill. Disabled option: 40% opacity plus its reason in text under the label (not a tooltip).

Replaces: `FormatSelector.tsx`, the "Blog + Social" / "Social only" radios in `app/(app)/campaigns/new/page.tsx:466-512`, `GenerationModeSelector.tsx`, `LengthSelector.tsx`, `TemplateSelector.tsx`, the LinkedIn "Personal Account" / "Company Page" radios in `PlatformConnectionCard.tsx`, and the platform tick list in `components/clipping/export/ClipCampaignAction.tsx` (a checkbox variant: `ChoiceGroup` with `multiple`).

Accessibility: `role="radiogroup"` with `aria-labelledby`; arrow keys (fixes the missing arrow support in button-built radio groups, review section 11); disabled reasons linked by `aria-describedby`; target size 44px.

### 4.11 `NumberStepper`

For Plan My Week post counts. A text input with `inputmode="numeric"` plus two 44x44 buttons (`Minus`, `Plus`) labelled with the thing counted: "Fewer LinkedIn posts", "More LinkedIn posts". The input has `role="spinbutton"` semantics through `type="number"`, a visible label ("LinkedIn posts per week") and min/max in the hint ("0 to 7"). Replaces the 28px "Decrease" / "Increase" buttons in `components/roadmap/PlanMyWeekClient.tsx`.

### 4.12 `Tooltip` and `Disclosure`

`Tooltip`: shows on hover and focus, stays while the pointer is over it, closes on Esc and blur (WCAG 1.4.13). Used only for the collapsed sidebar labels and icon-only buttons. Never the only place a reason lives: the LinkedIn Company Page reason in `PlatformConnectionCard.tsx` (today a `title` attribute) becomes inline text.

`Disclosure`: a button with `aria-expanded` and `aria-controls`, `ChevronDown` rotating 180 degrees when open. Replaces the settings chevron in `components/roadmap/PlanMyWeekClient.tsx:446` and the tips toggle in `app/(app)/campaigns/new/page.tsx:603`.

### 4.13 `SaveStatus`

For autosave on the Campaign page and article editor (replaces "Save social posts", "Save caption", "Save captions" and save on blur; review section 4).

States and copy: idle (nothing shown), "Saving" (Moving style text with `Loader2`), "Saved" (graphite, `Check`, fades to "Saved at 10:42" after 3 s), "Not saved. Retry" (danger, button). Debounce 800 ms after typing stops, and on blur. Leaving the page with unsaved changes shows the browser's leave prompt.

Accessibility: one `role="status"` region per page announces "Saved" at most once per 10 s and always announces "Not saved" (4.1.3).

### 4.14 `MediaThumb`

One thumbnail used by the Media tray, destination cards, the publish bar, the Content list and the Clips library.

| Prop | Notes |
|---|---|
| `item` | media item (image or video) |
| `size` | `xs` 32px (publish chips), `sm` 48px (lists), `md` 96px (tray), `lg` 160px (pickers) |
| `state` | `uploading` (progress bar along the bottom edge, percent in text), `processing` (dashed border, "Processing"), `ready`, `failed` (danger border, `CircleAlert`), `expired` |
| `featured` | highlighter tab on the top-left corner with the text "Featured" |
| `kind` | video shows a `Play` icon and the duration ("0:24") on a small ink strip; images show nothing extra |

Square crop (`object-cover`), 1px ink border, no radius. Alt: the item's alt text; if none, `alt=""` only when a visible text label next to it names the item, otherwise "Image 3 of 5, no alt text" (fixes empty alt on content images in Plan My Week).

### 4.15 `CodeBlock`

A value to copy exactly, with one button. Added 2026-12-24, Epic 35. Full spec: `ux-ai-agents-2026-12-24.md`, section 5.

`paper-deep` fill, 1px `border`, square, value in JetBrains Mono 0.875rem ink; it wraps and never scrolls sideways. The Copy button (`secondary`, `sm`) sits outside the `pre`, full width under the value below md. Each button is named after its block ("Copy server URL"). "Copied" shows for 2 seconds at the same width, with a polite status. If the browser refuses, the value is selected and an alert under the block says so. A second refusal is announced again, and the alert goes away once the value is copied, by the button or by hand. No syntax colours, title bar or line numbers. The component never logs, stores or sends the value.

---

## 5. Create choices

### 5.1 Where it opens

The sidebar "Create" button (and the mobile top bar button) opens a `Dialog` (`md`, 512px) titled "Create". The same four choices render inline (as a `ChoiceGroup`-style list of cards) on the Dashboard and Content empty states, so a new user sees them without opening anything. See Decision D4.

### 5.2 Layout

```
+------------------------------------------------------+
| Create                                          [X]  |
| For Acme                                             |   graphite, active Client
|                                                      |
| +--------------------------------------------------+ |
| | [PenLine]  Write from my notes                   | |
| |            Paste notes or talk them through.     | |
| |            PersonnaPress writes the article and  | |
| |            posts in Acme's voice.                | |
| +--------------------------------------------------+ |
| +--------------------------------------------------+ |
| | [ImagePlay] Post my media                        | |
| |            Start from a video or images. Pick    | |
| |            where it goes, then review the text.  | |
| +--------------------------------------------------+ |
| +--------------------------------------------------+ |
| | [Scissors] Make clips from a recording           | |
| |            Open a long video, find the best      | |
| |            moments and post them as clips.       | |
| +--------------------------------------------------+ |
| +--------------------------------------------------+ |
| | [CalendarRange] Plan my week                     | |
| |            A week of posts from one brief,       | |
| |            scheduled across your platforms.      | |
| +--------------------------------------------------+ |
|                                                      |
| 7 of 10 Campaigns used this month.                   |   graphite, only when a limit applies
+------------------------------------------------------+
```

Each choice is a link styled as an interactive `Card` (white, 1px border; hover and focus show the hard shadow). Titles in Inter 16px 600; descriptions graphite 14px. Icons 20px, ink. No numbering: the four are alternatives, not steps.

| Choice | Goes to | First screen |
|---|---|---|
| Write from my notes | `/campaigns/new` | Notes page. A `ChoiceGroup` (segmented) at the top: "Article and posts" / "Posts only". From the Blog "New article" button, "Article and posts" is preselected (`/campaigns/new?type=blog_full`; the page must read this value). |
| Post my media | `/campaigns/new/media` (new route) | Upload, then "Choose where it goes" (section 5.3) |
| Make clips from a recording | `/clients/{id}/clips` with the open-file picker focused | Clips library; "Open a recording" |
| Plan my week | `/roadmap/new` | Plan My Week brief |

### 5.3 "Post my media" flow (reuses the clip dialog pattern)

Three steps, shown as a small stepper ("1 Add media, 2 Choose where it goes, 3 Review") because it is a real sequence.

1. **Add media.** A drop zone plus "Choose files" button. Accepts images (JPEG, PNG, WebP) and videos (MP4, MOV). Each file becomes a `MediaThumb` with its own progress. "Continue" is enabled when at least one file is uploaded; videos may still be processing.
2. **Choose where it goes.** One row per connected platform, built on `ChoiceGroup` with `multiple` (the pattern in `components/clipping/export/ClipCampaignAction.tsx:202-330`):
   - Platforms the media fits are ticked, with the format the app chose: "Instagram, Reel", "LinkedIn, Video", "X, Video".
   - Platforms it does not fit are unticked with the reason in plain text: "Threads: this video is 6:10; Threads takes up to 5:00." A platform that can still post text says "Text only" and stays selectable.
   - The format can be changed per row with a small segmented `ChoiceGroup` limited to formats the media fits.
   - Unconnected platforms: one line at the foot: "Connect Facebook or Threads to post there." linking to Connections (returns here after OAuth).
   - Optional field "Anything to say about it?" (a short notes field, 0 to 2,000 characters): context for the post text.
   - Button: "Write posts".
3. **Review.** The Campaign page opens with every chosen destination card already set to its format and media, and the post text being written (Writing). No blog part.

Copy for the "Choose where it goes" fit reasons comes from the backend fit results (`VideoAsset.fits` in `lib/types.ts`), not from frontend lists.

### 5.4 States

| State | Treatment |
|---|---|
| No Client yet | Dialog body is a single message: "Create a Client first. Everything you make belongs to one." Button "New client". |
| Trial ended or past due | All four cards disabled; `InlineAlert` (act) at top: "Your trial has ended. Your work is still here; subscribe to create more." Button "See plans". |
| Campaign limit reached | Choices 1 and 2 disabled with the reason under each: "You have used 10 of 10 Campaigns this month. Resets on 1 Jan." Choices 3 and 4 follow their own allowances. |
| Plan My Week allowance used | Choice 4 disabled: "You have used all week plans for this month." |
| Browser cannot open recordings | Choice 3 still enabled; the Clips page explains (existing capability gate). |

Accessibility: the dialog title is "Create"; each card is a link with its title as accessible name and its description linked by `aria-describedby`; disabled cards use `aria-disabled` and stay focusable so the reason is heard.

---

## 6. Campaign page: Media tray and destination card

These two replace the featured image panel, the image pool and the video pool, and the per-platform social editors (review section 4). The blog part (article editor) is unchanged in this step.

### 6.1 Page order

```
Desktop (1024px and up), content width 1080px for this page only
+--------------------------------------------------------------------+
| Back to Content                                                    |
| Spring launch                         [Needs review]   Saved 10:42 |
| From notes, 3 Dec                                                  |
+--------------------------------------------------------------------+
| MEDIA TRAY (sunken strip, full width)                              |
+--------------------------------------------------------------------+
| [Article] [Posts (4)]      tabs only when the Campaign has an      |
|                            article; otherwise posts show directly  |
+--------------------------------------------------------------------+
| destination card: Instagram                                        |
| destination card: LinkedIn                                         |
| destination card: X                                                |
| destination card: Facebook (Not included)                          |
| Connect Threads to post there.                                     |
+--------------------------------------------------------------------+
| PUBLISH BAR (sticky): chips per included post | Approve / Publish  |
+--------------------------------------------------------------------+
```

The article and the posts are tabs on desktop too (not the old 60/40 split) so posts are no longer squeezed. Mobile: tabs are "Article", "Media", then one tab per included platform (fixes the missing Instagram, Facebook and Threads tabs). The tab list scrolls horizontally on narrow screens with visible edge fades; each tab is at least 44px tall.

### 6.2 Media tray

**Layout.** A full-width band, `paper-deep` fill, 1px `border` top and bottom, 16px padding. Header row: "Media" (H2 at 1rem Inter 600, not Playfair: it is a tool, not a section of prose), count ("5 items"), and actions on the right: "Add media" (secondary, `Upload`), "Generate image" (secondary, `Sparkles`, with "2 of 3 left" as text). Below: a wrapping grid of `MediaThumb` `md` (96px) with 12px gaps. After two rows, "Show all 14" (quiet button) expands. No horizontal scrolling strip.

Each item:
```
+----------+
|Featured  |   highlighter tab (featured image only)
|  image   |
|          |
|     0:24 |   duration strip (video only)
+----------+
Used in: Instagram Reel, LinkedIn
[...] menu
```
- Under the thumb, one graphite line "Used in: Instagram Reel, LinkedIn" or "Not used yet".
- A 44px `MoreHorizontal` menu button with: "Make featured image" (images only), "Edit alt text", "Replace", "Remove". Replace is always available (it is an upload, not an AI regeneration; fixes review item 19).
- Remove: if the item is used by a post, `ConfirmDialog`: "Remove this video?" consequences "It is used by Instagram Reel and LinkedIn Video. Those posts will need new media." Confirm "Remove video".
- Dropping files anywhere on the tray uploads them (with "Add media" as the keyboard and touch path). Dragging to reorder is not offered here; order is set per post.

**Item states** (via `MediaThumb`): Uploading (progress and percent), Processing video (dashed border, "Processing"), Ready, Failed ("Upload failed." plus "Retry" in the menu and on the thumb), Expiring (videos with `expires_at` within 3 days: graphite line "Expires in 2 days"), Expired ("Expired. Upload again.").

**Featured image.** Exactly one image can be featured. When the Campaign has an article, the first generated or uploaded image is featured by default. Making another image featured moves the tab; it does not change what posts already use.

**Empty tray.** One inline line inside the band: "No media yet. Add images or a video, or generate an image." with the two buttons. The band stays visible so the place is learnt.

**Read-only** (Campaign Published): add, generate, replace and remove are hidden; alt text stays editable for media not yet published.

**Copy rules.** "Generate image" never says "Regenerate" when there is no image yet. When the AI allowance is used: "Generate image" disabled with "No image generations left this month."; "Add media" stays enabled.

Accessibility: the tray is a `section` with `aria-labelledby` on its heading; items are a `ul`; each thumb has alt text, and the menu button's name includes the item ("Options for image 2, Spring banner"); upload progress is announced politely at start, at completion and on failure only; drop zone has a button alternative (2.5.7 dragging movements).

### 6.3 Destination card

One card per **connected** platform, always present. Inside, in this order: header, format, media, post text, ready line.

```
+--------------------------------------------------------------------+
| [IG] Instagram   acme.studio                        [Needs review] |
+--------------------------------------------------------------------+
| Format                                                             |
| ( Post ) ( Carousel ) (*Reel*) ( Story )                           |
| A vertical video, shown in Reels and the feed. Up to 15 minutes.   |
|                                                                    |
| Media                                             Choose from media|
| [thumb 0:24]                                                       |
|                                                                    |
| Post text                                                          |
| +----------------------------------------------------------------+ |
| | We spent three months rebuilding the ...                       | |
| +----------------------------------------------------------------+ |
|                                                    312 / 2,200      |
|--------------------------------------------------------------------|
| [CircleCheck] Ready: Reel with a 0:24 video.                       |
+--------------------------------------------------------------------+
```

**Header.** `PlatformIcon`, platform name (Inter 16px 600), account line in graphite ("acme.studio", "LinkedIn, FastiAds page"), the post's `StatusBadge` on the right, and a quiet "Remove from Campaign" in the card's overflow menu.

**Format.** `ChoiceGroup` (segmented), only the formats the platform can publish today (`PUBLISHABLE_FORMATS_BY_PLATFORM`, `backend/app/services/post_formats.py:98`). A one-line hint under it for the selected format:

| Format | Platforms | Hint |
|---|---|---|
| Post | all | "Text with up to one image." |
| Poll | X, LinkedIn | "A question with 2 to 4 choices." |
| Thread | X | "A chain of connected posts." |
| Carousel | Instagram, Threads | Instagram: "2 to 10 images people swipe through." Threads: "2 to 20 images or videos people swipe through." |
| Multi-image | X, LinkedIn | X: "Up to 4 images in one post." LinkedIn: "Up to 20 images in one post." |
| Story | Instagram, Facebook | "One image or a video up to 60 seconds, shown for 24 hours." |
| Document | LinkedIn | "Up to 10 slides people page through, made into a PDF." |
| Reel | Instagram, Facebook | Instagram: "A vertical video, up to 15 minutes." Facebook: "A vertical video, up to 90 seconds." |
| Video | X, LinkedIn, Threads | "One video in the post." Plus the limit: X up to 20 minutes, LinkedIn up to 30 minutes, Threads up to 5 minutes. |

The numbers above are read from `backend/app/services/video_constraints.py` (durations) and `backend/app/services/platform_limits.py` (item counts) as of 2026-12-03. The hints must be built from those values through the API (`constraint_map`), not typed into the frontend, so a limit change updates the copy.

Changing format while a video is processing or the post is publishing is disabled with the reason as text under the group: "Format is locked while the video is processing." (fixes review item 16).

**Media.** Shown for formats that use media. Shows the selected items as `MediaThumb` `sm` in order. "Choose from media" opens a `Dialog` (`lg`) listing tray items; items that do not fit the format are shown disabled with a reason ("Too long for a Facebook Reel: 2:10, limit 1:30"). Carousel and multi-image order is set with "Move earlier" / "Move later" buttons on each selected item (no drag). "Upload new" inside the picker adds to the tray and selects it.

**Post text.** `Field` with label "Post text", counter with the platform limit, autosave through `SaveStatus`. For Thread: one field per part, "Add part" below. For Poll: question plus choices. For Document: slide editor (existing `DocumentSlidePreview`), not changed in this step.

**Ready line.** The card's foot, separated by a 1px `border` rule, 13px:
- Ready: `CircleCheck` (success colour) "Ready: Reel with a 0:24 video."
- Not ready: `CircleAlert` (danger) "Not ready: choose a video for this Reel." When several things are missing, list them: "Not ready: add post text; choose 1 more image (Carousel needs at least 2)."
- Waiting: `Loader2` "Waiting for the video to finish processing."
The same sentence is used by the publish bar chip and by Publish now; there is one readiness source (the backend `validation` on each post, `backend/app/routers/campaigns.py:1080-1091`).

**Card states.**

| State | Treatment |
|---|---|
| Not included | Collapsed card: header row only, `Closed`-family "Not included" badge, body replaced by one line "Not in this Campaign." and secondary button "Add Instagram". Adding expands the card with the default format and starts writing post text if the Campaign has notes. |
| Writing | `moving` card tone (dashed border); post text area shows the typewriter line "Writing the Instagram post" (mono); format can be changed. |
| Needs review / Approved / Scheduled | Editable. Editing after approval: see below. |
| Publishing | Whole card read-only; dashed border; ready line becomes "Publishing to Instagram". |
| Published | Read-only; ready line becomes "Published Thu 18 Jun, 9:02 AM." with "View live" link (`permalink`). |
| Failed | `problem` tone; `InlineAlert` at the top of the card with the platform's message and fix ("Instagram refused the video: aspect ratio 1:1 is not allowed for Reels. Choose a 9:16 video.") and "Retry Instagram". |
| Not connected (platform the Client has not connected) | No card. One line under the cards: "Connect Facebook or Threads to post there." |

**Editing after approval.** Editing stays available on Approved and Scheduled Campaigns (no Edit toggle). The first change shows an `InlineAlert` (act) at the top of the page: "You changed the LinkedIn post, so this Campaign needs review again. It stays scheduled for Thu 18 Jun 2026, 9:00 AM, but will not go out until you approve it." The Campaign returns to Needs review. See Decision D5.

**Publish bar.** Sticky at the bottom. One chip per included post: `MediaThumb` `xs`, "Instagram Reel", and a state icon. A chip that is not ready is disabled and shows its reason as text when focused or tapped (a `Disclosure`, not a hover tooltip). Actions: "Approve" (Needs review), then "Publish now" and "Schedule" (Approved). "Publish now" is disabled while any included post is not ready, with "2 posts are not ready" as its reason, unless the user unticks those chips. After publishing, the page stays, the chips show Publishing then Published with "View live" (fixes review items 9 and 23).

Accessibility: each card is a `section` labelled by its platform name; the ready line is inside a `role="status"` region per card that announces changes politely; disabled chip reasons are reachable by keyboard; Tab order follows card order top to bottom; the sticky bar never hides the focused field (2.4.11), achieved with `scroll-padding-bottom` equal to the bar height.

---

## 7. Accessibility checklist (section 11 folded into the kit)

| Review gap | Fixed by |
|---|---|
| Focus not returned after closing dialogs (blog editor, video panel, media manager, tokens, connections) | `Dialog` automatic focus return (4.4) |
| No arrow keys in client switcher list and button-built radio groups | `ChoiceGroup` (4.10); client switcher list becomes a `menu` with arrow keys inside the `Dialog` sheet variant |
| Collapsed-sidebar tooltips on hover only | `Tooltip` on focus and hover (4.12) |
| Touch targets under 44px (Plan My Week steppers, settings chevron, toast close) | `NumberStepper` (4.11), `Disclosure` (4.12), `Button` sizes (4.1); toast close already 44px |
| Settings chevron without `aria-expanded` | `Disclosure` (4.12) |
| Errors not announced (Plan My Week, approve footer, post editor, Meta page picker) | `InlineAlert` with `role="alert"` and `FieldError` (4.7) |
| Content images with empty alt in Plan My Week | `MediaThumb` alt rule (4.14) |
| Company Page reason only in a `title` tooltip | Inline reason text; `Tooltip` never the only carrier (4.12) |

After the kit lands, every page is checked against WCAG 2.2 AA with axe plus a keyboard-only pass and a VoiceOver/NVDA pass on: Dashboard, Content, Campaign page, Create, Blog, article editor, Clips, Plan My Week, Client tabs, Account.

---

## 8. Decisions (all approved by Boris on 2026-12-03, as recommended; upgrade anchor kept as `#choose-plan`)

Only true product decisions. Each has the default this document uses.

| # | Decision | Recommendation (used in this document) | Alternative |
|---|---|---|---|
| D1 | What users call the text they start with | **"Notes"**, retire "Brain Dump" in the UI ("Write from my notes", "Your notes"). Plain, matches the Create choice. | Keep "Brain dump" (sentence case) as a branded term. |
| D2 | Label for the `feed` format | **"Post"** on every platform: it is the plain, single post. | "Feed" everywhere (today), or per-platform names ("Feed post" on Instagram and Facebook, "Post" elsewhere). |
| D3 | "Plan" means two things (subscription plan, Plan My Week output) | Keep **"plan"** for the subscription; call a Plan My Week output a **"week plan"**. | Rename the subscription to "Subscription" and keep "plan" for Plan My Week. |
| D4 | How Create opens | A **dialog** from the sidebar, with the same four cards inline on empty Dashboard and Content pages. | A full `/create` page (bookmarkable, one more page load). |
| D5 | Editing an Approved or Scheduled Campaign | Allowed; the Campaign returns to **Needs review**, **keeps its scheduled time**, and is **held** until approved again. | Editing removes the schedule (user schedules again), or edits after approval skip re-review. |
| D6 | PDF in the Media tray | **Not in this step.** LinkedIn Document stays "made from slides"; the tray takes images and video. | Allow uploading a PDF for LinkedIn Document (needs backend upload, validation and rendering changes). |
| D7 | A status for writing in progress | Add **"Writing"** (Moving family) for Campaigns, posts and week plans. | Show "Needs review" with a progress line under it (the review's set, without a new word). |
| D8 | Connection states beyond Connected / Not connected | Design **"Reconnect needed"** and **"Missing permission"** now; render them only once the backend exposes token expiry and scopes. | Infer them from the last publish error (no backend change, less reliable). |
| D9 | Client in the sidebar | **One "Client" item** with tabs (Profile, Brand voice, Connections); the client list lives in the switcher ("All clients"). | Three items (Profile, Brand voice, Connections) in a client group. |
| D10 | Unconnected platforms on the Campaign page | **One quiet line** ("Connect Facebook or Threads to post there.") under the cards. | A collapsed card per unconnected platform with "Connect". |
| D11 | Article and posts layout on desktop | **Tabs** ("Article", "Posts") instead of the 60/40 side-by-side split. | Keep side by side and widen the content area. |
