# UX review of the whole PersonnaPress app

Date: 2026-12-02. Reviewer: Sally (UX). Scope: the signed-in app plus sign-up and onboarding. The public marketing pages are out of scope.

Method: seven read-only code walks of `frontend/` (create flows, lists, clips, blog, auth and account, clients and connections, Plan My Week and the app shell) plus a live walk of the Campaign page and clip studio on 2026-12-02 through the tunnel. Items marked **(seen live)** were observed in the running app; the rest come from reading the code and should be confirmed in a browser before each fix. Paths are relative to `frontend/`.

## The core problem

The experience spec (`ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md`) describes one shape of work: a brain dump becomes a Campaign with a blog post, an X post, a LinkedIn post and one featured image, reviewed on one page. Since then the app gained images, carousels, Stories, Reels, video, LinkedIn documents, five more platforms, Plan My Week, a headless blog and the clip studio. The spec was never updated, so each feature found its own corner, its own names and its own components.

Picture Marcus. He has a 20-second product video and wants it on Instagram and LinkedIn by lunch.
1. He has to write a brain dump first, because "New Campaign" only takes text.
2. He scrolls past a blog post and a featured image he does not need.
3. He uploads the video in one panel.
4. He switches Instagram to Reel and LinkedIn to Video further down.
5. He picks the video again in each, saves each caption, and approves.
6. The Instagram chip then says "Requires a featured image" **(seen live)**, although his Reel is valid.

He did everything right and the app said no. Across the app, the same pattern repeats: the app is organised around how it was built, not around what people arrive with (notes, a video, images, a recording, a week to plan). Its building blocks were copied rather than shared, so the same idea looks and behaves differently on every page.

## 1. Fix first: broken or misleading (small changes, high impact)

**Broken or blocking**

| # | Problem | Where |
|---|---|---|
| 1 | No password reset exists: no link on login, no page, no endpoint. A user who forgets their password is locked out. | `LoginForm.tsx` |
| 2 | Instagram publish chip blocked by "Requires a featured image" even for a valid Reel, Carousel or Story **(seen live)**. Facebook and Threads chips likewise demand text fields whatever the format. | `approval-panel.tsx:1012-1046`, `:1384-1403` |
| 3 | Plan My Week "Save settings" saves nothing (it only closes the panel). Blog title edits on a plan stay in the browser. An approved plan keeps polling every 2 s and "Approve All & Schedule" stays clickable. | `PlanMyWeekClient.tsx:287-290`, `PostEditPanel.tsx:69-73`, `RoadmapReviewClient.tsx:38-41`, `lib/types.ts:402` |
| 4 | Settings is a placeholder that tells users to edit the database or `.env`. The privacy and terms pages send users there to delete their account or export data, which they cannot do anywhere. | `settings/page.tsx:21-24`, `(public)/privacy/page.tsx:218,240,261`, `terms/page.tsx:111` |
| 5 | If the subscription request fails, Account sends the user to /login, which bounces back to /dashboard: Account silently cannot be reached. | `account/page.tsx:35-37`, `proxy.ts:74-77` |
| 6 | On a computer that cannot encode video, clip export says "cloud", but cloud export is always off: no way to export. | `lib/clipping/capabilities.ts:109-116`, `export/target.ts:36-42` |
| 7 | With no connections, the publish footer shows only "Connect a platform to publish" and hides Headless Blog, which needs none. `handleHeadlessPublish` is never called. | `approval-panel.tsx:435`, `:752`, `:985-994` |
| 8 | On a social-only Campaign, X and LinkedIn sections disappear when their text is empty, so they can never be switched to Video or Multi-image. | `ApprovalGateClient.tsx:378-379`, `SocialPostEditors.tsx:368-372` |
| 9 | "Publish now" ignores the per-format readiness checks the page already has; problems appear only afterwards ("skipped - no content or image"). | `approval-panel.tsx:826`, `:1082` |
| 10 | Dead links: "Upload content" lands on the questionnaire (the `mode` value is never read); the Analytics reconnect link points to `/connections`, which does not exist; an OAuth error with a missing state cookie redirects through `/clients` and is lost. | `VoiceSetupPage.tsx:310-316`, `PlatformUnavailableState.tsx:119`, `api/auth/linkedin/callback/route.ts:32-34` |

**Misleading**

| # | Problem | Where |
|---|---|---|
| 11 | Every normal Campaign shows "Instagram will be skipped at publish - no image attached" on the Instagram Feed section. | `ApprovalGateClient.tsx:381`, `SocialPostEditors.tsx:761-765` |
| 12 | "Skip this step" in the voice questionnaire submits it. | `VoiceQuestionnaire.tsx:225` |
| 13 | "Resend" says sent even when sending failed. | `VerifyEmailClient.tsx:32-34` |
| 14 | Disconnect failures are swallowed. | `PlatformConnectionCard.tsx:204-206` |
| 15 | Arrow keys on the format radios save each format in turn and can start drafting jobs. | `FormatSelector.tsx:65-71` |
| 16 | Format choices stay clickable while a video is processing; the server refuses afterwards **(seen live)**. | `FormatSelector.tsx` |
| 17 | Campaign list shows the Client's current connections on published rows, not where the post went. | `CampaignList.tsx:50-52` |
| 18 | Calendar places published Campaigns by `updated_at`, not publish time, and never shows items waiting for review. | `ContentCalendar.tsx:41-47`, `useCalendarCampaigns.ts:13-14` |
| 19 | "Replace image" (an upload) is disabled when AI regenerations run out; the article editor says "Replace" when there is no image. | `ImagePanel.tsx:253`, `article-editor.tsx:457` |
| 20 | Upgrade links go to three places (`/account#choose-plan`, `/account`, the public `/pricing`), and the `#choose-plan` anchor does not exist for paid users. | `PlanMyWeekClient.tsx:314,509`, `campaigns/new/page.tsx:446` |
| 21 | The LinkedIn "Company Page" option can be picked and only fails at Save when the backend flag is off; with the flag off, choosing "Personal Account" saves nothing. | `PlatformConnectionCard.tsx:324`, `:433-435` |
| 22 | The trial banner sits outside the shell, under the fixed sidebar and top bar, and is read out on every page load. | `app/(app)/layout.tsx:20`, `TrialBanner.tsx:12-13` |
| 23 | "Publish now" jumps to /dashboard, so video upload and processing progress is never seen. | `approval-panel.tsx:824-832` |

## 2. Navigation, names and statuses

**What is wrong**
- **No sidebar entries for key lists.** There is no Campaigns item and no client list. "Back to Campaigns", "Go to Campaigns" and the clip origin note all lead to pages users cannot find again. Dashboard and Campaigns show the same list.
- **Settings and Account are confused.** Settings is an orphan placeholder, while the Account nav item uses the gear icon. Account has no profile section (email, password, delete account).
- **One thing, several names:**
  - "My Blog", "Article Manager", "Blog", "Headless Blog" and "delivery API".
  - "Plan My Week", "Roadmap", "Week Planning" and "Plan My Week with Content".
  - "Campaign", "Social Campaign", "Campaign Review" and "Untitled post".
  - "Caption", "Post text" and "Description".
  - "Re-analyze", "Rescan", "Relearning" and "Refresh profile".
  - "Brand Voice" and "Brand voice"; "Platform Connections" and "Connections".
- **Six status badge implementations** with different words, casing and colours:
  - "Pending Review" vs "PENDING APPROVAL".
  - Roadmap "Scheduled" means approved, while elsewhere it means a timed publish.
  - "Published" is solid green in one place and pale green in another.
  - "Current trial" is still shown after the trial ended.

**Recommend**
- **Sidebar:** Dashboard, **Create**, **Content**, Calendar, Clips, Blog, Plan My Week, Analytics; then Client (profile, voice, connections) and Account. Dashboard becomes a summary: what needs review, what goes out next, recent results.
- **Account** gets Profile (email, change password, delete account, export data), Plan and usage (all allowances including clipping), and Billing. Settings is removed and the legal pages point to Account.
- **One vocabulary** in a short glossary in the spec:
  - Campaign, Post, Article, Clip, Recording, Plan (for Plan My Week), Post text.
  - Blog (the area), and "Published" and "Hidden" for articles.
  - Sentence case for all labels and buttons.
- **One status set and one badge component:** Needs review, Approved, Scheduled, Publishing, Published, Partly published, Failed, Rejected (articles: Published, Hidden; never "draft").
- **One upgrade destination:** Account, Plan section, for everyone, with the button always labelled "See plans".

## 3. Creating: one front door

**What is wrong**
- **"New Campaign" accepts text only.** People who start from media must invent a brain dump.
- **Articles cannot be started from the blog area.**
- **Plan My Week posts can only be text plus one image.**
- **The best creation pattern in the app is hidden in the clip studio:** "Make a Campaign from this clip" asks "Choose where it goes", preselects platforms the video fits and explains the rest.

**Recommend**
- **A single Create button** with four choices:
  - **Write from my notes** (Blog + social, or Social only).
  - **Post my media**: upload a video, images or a PDF first.
  - **Make clips from a recording**.
  - **Plan my week**.
- **Post my media** reuses the clip dialog:
  1. Upload.
  2. The app shows the platforms and formats it fits, preselected, with reasons for the rest.
  3. The app writes the post text in the Client's voice.
  4. The user reviews with every format already set.

  Marcus goes from seven steps to three.
- **Blog gets "New article"**, opening Create with Blog + social preselected.
- **In Plan My Week**, show the format on each planned post and allow the same formats as a Campaign over time (start with "Add a video" for Reel and Video).

## 4. The Campaign review page

**What is wrong**
- **Three separate media stores:** the featured image, the image pool (visible only after choosing a carousel-like format) and the video pool (far above the picker that uses it).
- **Four save models:** "Save social posts", save on blur, "Save caption" and "Save captions".
- **Readiness checks shown three ways,** with toast-only errors.
- **The format picker hides behind an Edit toggle** after approval.
- **On mobile, Instagram, Facebook and Threads have no tab.**
- **Social editing is squeezed** next to the blog.

**Recommend**
- **One Media tray** at the top for every image, video and PDF, with thumbnails. The featured image is one item in it, marked as such.
- **One card per destination**, always present for connected platforms ("Not included" with "Add" when empty). Inside each card, in order:
  1. Format with a one-line hint.
  2. Media picked from the tray.
  3. Post text with its counter.
  4. A ready line naming exactly what is missing.
- **Autosave with a visible "Saved"** replaces every Save button except Approve.
- **The publish bar uses the same ready lines.** Each chip shows format and thumbnail, a disabled chip says why, and Publish now never contradicts the cards. After publishing, stay on the page with per-platform progress and "View live" links.
- **Editing stays available after approval.** A text change returns the Campaign to Needs review, with a note saying so.
- **Mobile:** one tab per included platform, plus Blog and Media.

## 5. Plan My Week

**What is wrong**
- Settings are not saved (see item 3 in section 1).
- The generation screen always says "Drafting LinkedIn posts..." and "Drafting X posts..." even when those are off, and never mentions Facebook or Instagram.
- The week grid needs about 1260 px inside a 1024 px content area, so desktop users scroll sideways.
- Removing a post lives only in the browser until approval; a reload loses it. Published posts still offer Remove.
- "Approve All & Schedule" has no summary or confirmation of what will be scheduled where.

**Recommend**
- **Save plan settings for real.** Show only the progress lines for platforms that are on.
- **Let the week grid fit the page:** a list per day on narrower screens, or a wider content area for this page.
- **Save removals immediately** with an Undo toast, and hide Remove on published posts.
- **Before scheduling, show a short summary** ("12 posts: 5 LinkedIn, 7 X, Mon to Fri, 9:00 AM") on the button area.

## 6. The clip studio

**What is wrong**
- **About twelve panels on one page.** Transcribe and Find clips are separate manual clicks.
- **The file is kept in memory only.** Users pick it again after a reload, and reframe and export ask for it with no picker of their own.
- **Controls are disabled without a reason.**
- **"Create Campaign" is hidden** until an export exists.
- **"Accept" changes nothing downstream.**

**Recommend**
- **A stepper with one visible next action:** 1 Prepare, 2 Transcribe and find clips (one button), 3 Pick clips, 4 Edit (tabs: Trim, Clean up, Reframe, Captions), 5 Export, 6 Post.
- **One sticky banner when the file is needed,** with the picker in it. Remember the file handle where the browser allows.
- **"Post" is visible as a step** that says "Export the clip first".
- **A one-line reason next to every disabled control.**
- **"Accept" means "keep"**, and kept clips group at the top.

## 7. Finding and showing content

**What is wrong**
- **Nowhere shows everything going out.**
- **No list shows a thumbnail.**
- **Only Analytics links to live posts.**
- **The Calendar** leaves out items waiting for review and shows Campaigns, not posts.
- **Each list has its own layout,** badge and date format.

**Recommend**
- **Content page:** one list of Campaigns. Each row shows:
  - a thumbnail and the title
  - the source ("From notes", "From media", "From a clip", "Plan My Week")
  - one chip per post (platform, format, status), such as "Instagram Reel, Published"
  - the scheduled or published time
  - "View live" links

  Filters: status (with Partly published), platform, format, source, and search.
- **Calendar shows posts** at their real time, with items waiting for review shown faintly, plus a platform filter.
- **Blog list** adds a thumbnail, a live link and search. **Clips library** adds video thumbnails, and "In a Campaign" becomes a link.

## 8. Clients, brand voice and connections

**What is wrong**
- **Clients are reachable only through the switcher's "+ New client".** "Skip for now" on the new-client form redirects somewhere unexpected.
- **Once a voice profile is ready,** the client page says only "Voice profile has been generated." with no link to view or edit it. The voice preview exists only in onboarding.
- **Connection cards are built four different ways** (OAuth link, inline form, GitHub card, grouped Meta card whose title changes to "Threads").
- **Status is only Connected or Not connected:** no expiry, no "reconnect needed", no missing permission.
- **OAuth success and error values stay in the URL,** so a reload repeats the toast. OAuth always returns to `/connections` rather than the tab the user started from.
- **Destructive actions undersell their effect:**
  - Delete client does not mention the voice profile, files or tokens, or that it cannot be undone.
  - The two "re-analyze" dialogs contradict each other ("cannot be undone" vs "previous profile will be kept").
  - Revoke token is not styled as dangerous.
  - A native `window.confirm` is used in one place.
- **Deleting the active client switches to another client** without saying so.

**Recommend**
- **A Client area with three tabs:** Profile, Brand voice (with a preview sentence and Edit), Connections. Plus a small client list reachable from the switcher ("All clients").
- **One connection card pattern:**
  - Platform icon, account name and where it posts (for example "LinkedIn, FastiAds page").
  - Status: Connected, Reconnect needed, or Missing permission.
  - One primary action and one quiet "Disconnect".
  - Meta platforms as three cards that share one sign-in.
- **Show the LinkedIn Company Page option only when it can work.** Otherwise explain inline, not in a tooltip.
- **Clear the OAuth values from the URL after showing the result,** and return to where the user started.
- **Destructive dialogs list exactly what is removed** and say when it cannot be undone. Use one danger style.

## 9. Sign-up, onboarding and account

**What is wrong**
- **No password reset** (item 1 in section 1).
- **After sign-up, only an inline line says to check email.** It does not show the address and offers no resend. Arriving at the verify page without the email means typing it again.
- **Onboarding counts its steps inconsistently.** Step 1 has no progress indicator, step 2 has no heading, and the questionnaire has its own "Step N of 3" inside onboarding's steps.
- **The skip links have different wording on every step.** "Skip for now" on step 1 skips all of onboarding.
- **The 20-character minimum for the brain dump is never stated.** The button just stays disabled.
- **An error says "Go back to Step 1." but there is no back button.**
- **Trial end is only discovered after the server refuses an action.** Past-due and canceled users see no banner.

**Recommend**
- **Add "Forgot password?"** with a reset email and a reset page.
- **After sign-up, show a full "Check your inbox" page** with the address, a resend button and "Wrong email?".
- **One progress indicator for all four onboarding steps,** with headings on each, a Back button, and one consistent "Skip this step" plus one "Finish later". State the minimum length under the brain dump ("At least 20 characters").
- **Show plan state before actions:** a quiet usage line where limits apply, and a banner for past-due and canceled as well as expired trials.

## 10. Shared building blocks (design system)

**What is wrong**
- **Buttons:** one shared `Button` is used in 23 files, while 226 buttons are hand-written and about 48 primary styles are copied by hand. `Button` has no size, loading or link option.
- **Repeated, unshared pieces:**
  - about 6 status badges
  - 7 empty states
  - 1 shared dialog plus 5 hand-built ones and a native confirm
  - 21 hand-made loading placeholders next to `Skeleton`
  - one `loading.tsx` and no `error.tsx`
- **Six page headings use a serif** that is not the brand display font. Hundreds of raw hex colours are used instead of theme tokens, with five different error reds.
- **Toasts:**
  - every toast, including success, is announced as an alert
  - they vanish after 5 s with no pause on hover
  - they collide with the sticky footers
  - the trial reminder is a second, separately built toast

**Recommend**
- **Before the larger redesigns, add a small shared kit and move pages onto it as they are touched:**
  - `Button` (variants, sizes, loading, link)
  - `StatusBadge` (the one status set)
  - `EmptyState`
  - `Dialog` and `ConfirmDialog` (always returning focus)
  - `PageHeader` (one heading style, back link, subtitle)
  - `Card`
  - `FieldError`
  - `Toast` (polite for success, pause on hover, placed above sticky footers)
- **Replace raw hex colours with tokens,** one danger colour, and remove the duplicate `highlight` / `highlighter` tokens.
- **Add `loading.tsx` and `error.tsx`** for each main section.

## 11. Accessibility

**Gaps found**
- **Focus is not returned** after closing several dialogs (blog editor, video panel, media manager, tokens, connections).
- **No arrow-key support** in the client switcher list or the radio groups that are built as buttons.
- **Collapsed-sidebar tooltips** appear on hover only.
- **Touch targets under 44 px:** Plan My Week steppers (28 px, labelled only "Decrease" and "Increase"), the settings chevron (no `aria-expanded`), and the toast close button.
- **Errors not announced** in Plan My Week, the approve footer, the post editor and the Meta page picker.
- **Content images** with empty alt text in Plan My Week.
- **The Company Page reason** exists only in a `title` tooltip.

**Done well:** status chips always carry text; the mobile drawer and the week editor drawer trap and return focus.

**Recommend:** fix the items above as part of the shared kit (most come from hand-built pieces). Check every page against WCAG 2.2 AA once the kit is in place.

## Suggested order

1. **Section 1, broken and blocking (items 1 to 10).** Two or three stories. Password reset and the Instagram chip first.
2. **Section 1, misleading (items 11 to 23).** One or two stories of small fixes.
3. **Shared kit (section 10) and names and statuses (section 2).** Everything later gets cheaper and consistent.
4. **Update the experience spec (`EXPERIENCE.md`)** with the glossary, status set, sidebar, Create choices, Media tray and destination card, so the larger stories are written against one agreed design.
5. **Campaign page media model (section 4).**
6. **Content list and Calendar (section 7).**
7. **Post my media (section 3).**
8. **Clients and connections (section 8), onboarding and account (section 9).**
9. **Plan My Week (section 5) and clip studio stepper (section 6).**
